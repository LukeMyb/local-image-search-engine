import os
import json
import time
import threading
from typing import Optional
import numpy as np
from PIL import Image, ImageOps

from core.database import ImageDatabase


def _build_dct_matrix(n: int = 32) -> np.ndarray:
    """
    n×n の 1次元 DCT-II 変換行列を事前計算する（scipy不要・NumPyのみで高速計算可能）。
    """
    k = np.arange(n, dtype=np.float64)[:, None]
    i = np.arange(n, dtype=np.float64)[None, :]
    matrix = np.cos((np.pi / n) * (i + 0.5) * k)
    matrix[0, :] *= np.sqrt(1.0 / n)
    matrix[1:, :] *= np.sqrt(2.0 / n)
    return matrix


_DCT_32 = _build_dct_matrix(32)
# 8bit (0..255) のポップカウント参照テーブル（NumPyバージョンに依存せず高速にハミング距離を算出）
_POPCOUNT_LUT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


def _hamming_distances_u64(target: np.uint64, candidates: np.ndarray) -> np.ndarray:
    """
    uint64 の単一ハッシュ値と、uint64 配列とのハミング距離を一括計算する。
    """
    xor = np.bitwise_xor(candidates, target)
    # (N,) uint64 -> (N, 8) uint8 にビュー変換して LUT でビット数を合計
    byte_view = xor.view(np.uint8).reshape(-1, 8)
    return _POPCOUNT_LUT[byte_view].sum(axis=1)


def compute_image_phash_and_meta(file_path: str) -> tuple[str, int, int, int]:
    """
    元画像全体から 64bit pHash (16桁16進文字列)、解像度 (width, height)、ファイルサイズ (bytes) を算出する。
    """
    file_size = os.path.getsize(file_path)
    with Image.open(file_path) as img:
        img = ImageOps.exif_transpose(img)
        width, height = img.size

        # 32x32 グレースケールへ縮小して 2D-DCT を計算
        gray = img.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
        pixels = np.asarray(gray, dtype=np.float64)

    dct = _DCT_32 @ pixels @ _DCT_32.T
    dct_low_freq = dct[:8, :8]

    # DC成分 (0,0) を除く63個の中央値を基準に64bitハッシュ化（明度変化に強い）
    flat = dct_low_freq.flatten()
    median = float(np.median(flat[1:]))

    bits = flat > median
    hash_int = 0
    for bit in bits:
        hash_int = (hash_int << 1) | int(bit)

    return f"{hash_int:016x}", int(width), int(height), int(file_size)


def _load_rgb_for_compare(file_path: str, size: int = 64) -> Optional[np.ndarray]:
    """
    第2段階のRGB精密比較用に、元画像を小サイズRGB配列 (float32) として読み込む。
    """
    try:
        with Image.open(file_path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            resized = img.resize((size, size), Image.Resampling.BILINEAR)
            return np.asarray(resized, dtype=np.float32)
    except Exception:
        return None


def compute_rgb_similarity(arr_a: np.ndarray, arr_b: np.ndarray, hamming_dist: int) -> float:
    """
    2枚のRGB配列から視覚的一致度 (0.0〜100.0%) を算出する。
    色違い・構図違いの誤爆を抑えつつ、画質劣化やリサイズによる同一画像を 99.5〜100.0% で判定する。
    """
    diff = arr_a - arr_b
    mae = float(np.mean(np.abs(diff)))
    if mae > 22.0:
        return 0.0

    rmse = float(np.sqrt(np.mean(diff * diff)))

    # ゼロ平均正規化相互相関 (NCC) による構造類似度
    a_zero = arr_a - float(arr_a.mean())
    b_zero = arr_b - float(arr_b.mean())
    denom = float(np.linalg.norm(a_zero) * np.linalg.norm(b_zero))
    if denom > 1e-6:
        ncc = max(0.0, float(np.sum(a_zero * b_zero) / denom))
    else:
        ncc = 1.0 if rmse < 1.0 else 0.0

    if ncc < 0.90:
        return 0.0

    # 圧縮ノイズ・リサイズレベルの完全一致
    if hamming_dist == 0 and rmse <= 3.0 and mae <= 2.0:
        return 100.0

    mae_sim = max(0.0, 1.0 - mae / 255.0)
    rmse_sim = max(0.0, 1.0 - rmse / 255.0)
    score = (0.45 * mae_sim + 0.35 * rmse_sim + 0.20 * ncc) * 100.0
    return round(min(99.9, max(0.0, score)), 1)


def _image_quality_sort_key(img: dict) -> tuple:
    """
    グループ内で残すべき高画質画像を左端に並べるためのソートキー（降順相当にするため負値を使用）。
    優先順位: 解像度(width*height) -> PNG可逆優先 -> ファイルサイズ -> お気に入り -> ID昇順
    """
    pixels = (img.get("width") or 0) * (img.get("height") or 0)
    is_png = 1 if (img.get("ext") or "").upper() == "PNG" else 0
    file_size = img.get("file_size") or 0
    is_fav = img.get("is_favorite") or 0
    return (-pixels, -is_png, -file_size, -is_fav, img.get("id", 0))


class DuplicateDetector:
    """
    重複画像のハッシュキャッシュ構築と2段階重複検出を管理するクラス。
    """

    def __init__(
        self,
        db_path: str = "data/db/index.db",
        max_hamming: int = 8,
        aspect_tolerance: float = 0.03,
        min_similarity: float = 93.0,
    ):
        self.db_path = db_path
        self.max_hamming = max_hamming
        self.aspect_tolerance = aspect_tolerance
        self.min_similarity = min_similarity
        self.cache_path = os.path.join(os.path.dirname(db_path), "duplicate_groups_cache.json")

        self._lock = threading.Lock()
        self._scan_status = {
            "is_scanning": False,
            "phase": "idle",  # "idle" | "hashing" | "comparing" | "done" | "error"
            "current": 0,
            "total": 0,
            "target_folder": None,
            "error": None,
            "last_scanned_at": None,
        }
        # 検出済みグループキャッシュ: [{"group_id": str, "similarity": float, "image_ids": [int, ...]}]
        self._cached_groups: list[dict] = []
        self._load_groups_cache()

    def _load_groups_cache(self):
        if not os.path.exists(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self._cached_groups = data.get("groups", [])
                self._scan_status["last_scanned_at"] = data.get("last_scanned_at")
        except Exception as e:
            print(f"[DuplicateDetector] キャッシュ読み込みエラー: {e}")

    def _save_groups_cache(self, groups: list[dict], scanned_at: float):
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            with open(self.cache_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "last_scanned_at": scanned_at,
                        "groups": groups,
                    },
                    f,
                    ensure_ascii=False,
                )
        except Exception as e:
            print(f"[DuplicateDetector] キャッシュ保存エラー: {e}")

    def get_scan_status(self) -> dict:
        with self._lock:
            return dict(self._scan_status)

    def start_scan(self, folder: Optional[str] = None, force: bool = False) -> dict:
        """
        バックグラウンドスレッドで手動スキャン（ハッシュ計算 → 2段階重複検出）を開始する。
        すでにスキャン実行中の場合は現在のステータスをそのまま返す。
        """
        target_folder = folder.strip() if folder and folder.strip() else None

        with self._lock:
            if self._scan_status["is_scanning"]:
                return dict(self._scan_status)

            self._scan_status = {
                "is_scanning": True,
                "phase": "hashing",
                "current": 0,
                "total": 0,
                "target_folder": target_folder,
                "error": None,
                "last_scanned_at": self._scan_status.get("last_scanned_at"),
            }

        thread = threading.Thread(
            target=self._run_scan_worker,
            args=(target_folder, force),
            daemon=True,
        )
        thread.start()
        return self.get_scan_status()

    def _run_scan_worker(self, target_folder: Optional[str], force: bool):
        db = None
        try:
            db = ImageDatabase(db_path=self.db_path)

            # ---------------------------------------------------------
            # Phase 1: 未キャッシュ画像の pHash・メタデータ計算
            # ---------------------------------------------------------
            targets = db.get_images_for_hashing(folder=target_folder, force=force)
            total = len(targets)

            with self._lock:
                self._scan_status["phase"] = "hashing"
                self._scan_status["total"] = total
                self._scan_status["current"] = 0

            batch: list[tuple] = []
            batch_size = 100

            for idx, item in enumerate(targets, start=1):
                image_id = item["id"]
                file_path = item["file_path"]
                try:
                    phash, width, height, file_size = compute_image_phash_and_meta(file_path)
                    batch.append((phash, width, height, file_size, image_id))
                except Exception as e:
                    print(f"[DuplicateDetector] ハッシュ計算スキップ ({file_path}): {e}")
                    batch.append((None, 0, 0, 0, image_id))

                if len(batch) >= batch_size:
                    db.update_image_hashes_batch(batch)
                    batch.clear()

                if idx % 10 == 0 or idx == total:
                    with self._lock:
                        self._scan_status["current"] = idx

            if batch:
                db.update_image_hashes_batch(batch)
                batch.clear()

            # ---------------------------------------------------------
            # Phase 2: 2段階重複検出（第1段階: pHash+アスペクト比 / 第2段階: RGB精密比較）
            # ---------------------------------------------------------
            images = db.get_hashed_images(folder=target_folder)
            ignored_pairs = db.get_ignored_duplicate_pairs()
            detected_groups = self._detect_duplicate_groups(images, ignored_pairs=ignored_pairs)

            scanned_at = time.time()
            with self._lock:
                self._cached_groups = detected_groups
                self._scan_status["is_scanning"] = False
                self._scan_status["phase"] = "done"
                self._scan_status["last_scanned_at"] = scanned_at

            self._save_groups_cache(detected_groups, scanned_at)

        except Exception as e:
            print(f"[DuplicateDetector] スキャン中にエラーが発生しました: {e}")
            with self._lock:
                self._scan_status["is_scanning"] = False
                self._scan_status["phase"] = "error"
                self._scan_status["error"] = str(e)
        finally:
            if db is not None:
                db.close()

    def _detect_duplicate_groups(
        self,
        images: list[dict],
        ignored_pairs: Optional[set[tuple[int, int]]] = None,
    ) -> list[dict]:
        """
        ハッシュ済み画像リストから2段階方式で重複グループを検出する。
        戻り値: [{"group_id": str, "similarity": float, "image_ids": [int, ...]}]
        """
        n = len(images)
        if n < 2:
            return []
        ignored = ignored_pairs or set()

        # アスペクト比で昇順ソートし、比較対象を ±aspect_tolerance の範囲に限定する
        indexed = []
        for img in images:
            try:
                h_val = np.uint64(int(img["phash"], 16))
            except Exception:
                continue
            aspect = float(img["width"]) / float(img["height"])
            indexed.append((aspect, h_val, img))

        indexed.sort(key=lambda x: x[0])
        m = len(indexed)
        if m < 2:
            return []

        aspects = np.array([x[0] for x in indexed], dtype=np.float64)
        hashes = np.array([x[1] for x in indexed], dtype=np.uint64)
        sorted_imgs = [x[2] for x in indexed]

        # 第1段階: アスペクト比範囲内の pHash ハミング距離絞り込み
        candidate_pairs: list[tuple[int, int, int]] = []
        ratio_limit = 1.0 + self.aspect_tolerance

        right = 0
        for i in range(m - 1):
            max_aspect = aspects[i] * ratio_limit
            if right <= i:
                right = i + 1
            while right < m and aspects[right] <= max_aspect:
                right += 1
            if right <= i + 1:
                continue

            dists = _hamming_distances_u64(hashes[i], hashes[i + 1 : right])
            hit_offsets = np.nonzero(dists <= self.max_hamming)[0]
            id_i = sorted_imgs[i]["id"]
            for offset in hit_offsets:
                j = i + 1 + int(offset)
                id_j = sorted_imgs[j]["id"]
                pair_key = (id_i, id_j) if id_i < id_j else (id_j, id_i)
                if pair_key in ignored:
                    continue
                candidate_pairs.append((i, j, int(dists[offset])))

        total_candidates = len(candidate_pairs)
        with self._lock:
            self._scan_status["phase"] = "comparing"
            self._scan_status["total"] = total_candidates
            self._scan_status["current"] = 0

        if total_candidates == 0:
            return []

        # 第2段階: 候補ペアのみ RGB 精密比較
        rgb_cache: dict[int, Optional[np.ndarray]] = {}
        verified_pairs: list[tuple[int, int, float]] = []

        for idx, (i, j, h_dist) in enumerate(candidate_pairs, start=1):
            img_i = sorted_imgs[i]
            img_j = sorted_imgs[j]

            if img_i["id"] not in rgb_cache:
                rgb_cache[img_i["id"]] = _load_rgb_for_compare(img_i["file_path"])
            if img_j["id"] not in rgb_cache:
                rgb_cache[img_j["id"]] = _load_rgb_for_compare(img_j["file_path"])

            arr_i = rgb_cache[img_i["id"]]
            arr_j = rgb_cache[img_j["id"]]
            if arr_i is not None and arr_j is not None:
                sim = compute_rgb_similarity(arr_i, arr_j, h_dist)
                if sim >= self.min_similarity:
                    verified_pairs.append((i, j, sim))

            if idx % 20 == 0 or idx == total_candidates:
                with self._lock:
                    self._scan_status["current"] = idx

        if not verified_pairs:
            return []

        # Union-Find で連結成分（重複グループ）に集約
        parent = list(range(m))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: int, b: int):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i, j, _ in verified_pairs:
            union(i, j)

        comp_members: dict[int, set[int]] = {}
        comp_sims: dict[int, list[float]] = {}
        for i, j, sim in verified_pairs:
            root = find(i)
            comp_members.setdefault(root, set()).update((i, j))
            comp_sims.setdefault(root, []).append(sim)

        groups: list[dict] = []
        for root, member_indices in comp_members.items():
            if len(member_indices) < 2:
                continue
            member_imgs = [sorted_imgs[k] for k in member_indices]
            member_imgs.sort(key=_image_quality_sort_key)

            # グループ全体の類似度は最小値を採用（100%判定に差分が混ざらないようにするため）
            group_sim = round(min(comp_sims[root]), 1)
            image_ids = [img["id"] for img in member_imgs]
            group_id = f"grp_{'_'.join(str(x) for x in sorted(image_ids))}"

            groups.append({
                "group_id": group_id,
                "similarity": group_sim,
                "image_ids": image_ids,
                "_sort_total_size": sum(img["file_size"] for img in member_imgs),
            })

        # 一致度降順 → 枚数降順 → 合計サイズ降順
        groups.sort(
            key=lambda g: (-g["similarity"], -len(g["image_ids"]), -g["_sort_total_size"])
        )

        return [
            {
                "group_id": g["group_id"],
                "similarity": g["similarity"],
                "image_ids": g["image_ids"],
            }
            for g in groups
        ]

    def get_duplicates_payload(self, db: ImageDatabase, folder: Optional[str] = None) -> dict:
        """
        フロントエンドの DuplicateModal 向けレスポンスを組み立てる。
        キャッシュされたグループIDを現在のDB情報（未削除・最新お気に入り・最新タグ）で補完して返す。
        """
        target_folder = folder.strip() if folder and folder.strip() else None
        stats = db.get_hash_stats(folder=target_folder)
        folders = db.get_image_folders()

        with self._lock:
            cached_groups = list(self._cached_groups)

        # キャッシュ済みグループに登場するIDだけピンポイントでDBから取得（全件スキャンを回避して高速化）
        needed_ids: list[int] = []
        for g in cached_groups:
            needed_ids.extend(g.get("image_ids", []))
        img_map = db.get_duplicate_images_by_ids(needed_ids)
        ignored_pairs = db.get_ignored_duplicate_pairs()

        hydrated_groups = []
        for g in cached_groups:
            imgs = [img_map[iid] for iid in g.get("image_ids", []) if iid in img_map]
            if len(imgs) < 2:
                continue
            # グループ内のすべてのペアが除外登録済みであれば表示しない
            if ignored_pairs:
                has_unignored_pair = False
                for a_idx in range(len(imgs)):
                    for b_idx in range(a_idx + 1, len(imgs)):
                        ida, idb = imgs[a_idx]["id"], imgs[b_idx]["id"]
                        key = (ida, idb) if ida < idb else (idb, ida)
                        if key not in ignored_pairs:
                            has_unignored_pair = True
                            break
                    if has_unignored_pair:
                        break
                if not has_unignored_pair:
                    continue
            if target_folder and not any(img["folder"] == target_folder for img in imgs):
                continue

            imgs.sort(key=_image_quality_sort_key)
            hydrated_groups.append({
                "group_id": g["group_id"],
                "similarity": g["similarity"],
                "image_count": len(imgs),
                "images": imgs,
            })

        return {
            "groups": hydrated_groups,
            "cached_count": stats["cached_count"],
            "total_count": stats["total_count"],
            "folders": folders,
            "scan_status": self.get_scan_status(),
        }
