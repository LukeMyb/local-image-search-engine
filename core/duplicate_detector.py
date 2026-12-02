import os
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


class DuplicateDetector:
    """
    重複画像のハッシュキャッシュ構築と2段階重複検出を管理するクラス。
    """

    def __init__(self, db_path: str = "data/db/index.db"):
        self.db_path = db_path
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

    def get_scan_status(self) -> dict:
        with self._lock:
            return dict(self._scan_status)

    def start_scan(self, folder: Optional[str] = None, force: bool = False) -> dict:
        """
        バックグラウンドスレッドで手動スキャン（未キャッシュ画像のハッシュ計算）を開始する。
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
            targets = db.get_images_for_hashing(folder=target_folder, force=force)
            total = len(targets)

            with self._lock:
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

            # Step 2 でここに 2段階重複比較フェーズ (phase="comparing") を追加予定

            with self._lock:
                self._scan_status["is_scanning"] = False
                self._scan_status["phase"] = "done"
                self._scan_status["current"] = total
                self._scan_status["last_scanned_at"] = time.time()

        except Exception as e:
            print(f"[DuplicateDetector] スキャン中にエラーが発生しました: {e}")
            with self._lock:
                self._scan_status["is_scanning"] = False
                self._scan_status["phase"] = "error"
                self._scan_status["error"] = str(e)
        finally:
            if db is not None:
                db.close()

    def get_duplicates_payload(self, db: ImageDatabase, folder: Optional[str] = None) -> dict:
        """
        フロントエンドの DuplicateModal 向けレスポンスを組み立てる。
        """
        target_folder = folder.strip() if folder and folder.strip() else None
        stats = db.get_hash_stats(folder=target_folder)
        folders = db.get_image_folders()

        return {
            "groups": [],  # Step 2 で重複グループ一覧を返す
            "cached_count": stats["cached_count"],
            "total_count": stats["total_count"],
            "folders": folders,
            "scan_status": self.get_scan_status(),
        }
