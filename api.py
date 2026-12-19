from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
import os
import re
import random
from pydantic import BaseModel
from typing import List, Optional

from core.search import SearchManager
from core.duplicate_detector import DuplicateDetector


def _random_order_key(seed: int, image_id: int) -> int:
    """
    シード値と画像IDから決定論的な64bitハッシュ値（SplitMix64）を計算する。
    画像の追加・削除で要素数が変わっても、残存する画像同士の相対的なランダム順序を維持できる。
    """
    x = (seed ^ (image_id * 0x9E3779B97F4A7C15)) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return x ^ (x >> 31)

# POST リクエストで受け取るIDリストのデータ型を定義
class BatchImageRequest(BaseModel):
    ids: List[int]

# 絵柄タグ作成リクエストのデータ型定義
class StyleTagCreate(BaseModel):
    name: str
    image_ids: List[int]

# サーバーモード切り替えリクエストのデータ型定義
class ModeSwitchRequest(BaseModel):
    mode: str
    wait: bool = False

# アプリ設定更新リクエストのデータ型定義
class SettingsUpdateRequest(BaseModel):
    heavy_idle_timeout: Optional[int] = None
    style_threshold: Optional[float] = None

# 重複画像スキャンリクエストのデータ型定義
class DuplicateScanRequest(BaseModel):
    folder: Optional[str] = None
    force: bool = False

# 重複画像の個別削除（お気に入り引き継ぎ）リクエストのデータ型定義
class DuplicateResolveRequest(BaseModel):
    trash_id: int
    keep_ids: List[int]
    merge_metadata: bool = True

# 重複画像の一括削除リクエストのデータ型定義
class DuplicateResolveBatchItem(BaseModel):
    keep_id: int
    trash_ids: List[int]

class DuplicateResolveBatchRequest(BaseModel):
    items: List[DuplicateResolveBatchItem]
    merge_metadata: bool = True

# 重複候補の除外（重複ではない）リクエストのデータ型定義
class DuplicateIgnoreRequest(BaseModel):
    image_ids: List[int]

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    # サーバー終了時に重量ワーカーが動いていれば確実に停止してメモリを解放する
    search_manager.set_mode("light")

app = FastAPI(lifespan=lifespan)

# フロントエンド（React/Next.js等）からのアクセスを許可する必須設定 (CORS)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # LAN内の他端末（スマホ等）からもアクセスできるよう全オリジンを許可
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 検索マネージャーの初期化
search_manager = SearchManager()

# 重複画像検出マネージャーの初期化
duplicate_detector = DuplicateDetector()

@app.get("/image/{image_id}")
def get_image(image_id: int):
    """
    画像IDを受け取り、ローカルのファイルパスを特定してブラウザに画像データを配達する
    """
    # SearchManagerのデータベース接続を借りて、IDから画像情報を取得
    image_data = search_manager.db.get_image_by_id(image_id)
    
    # データベースにIDが登録されていない場合のエラー
    if not image_data or not image_data['file_path']:
        raise HTTPException(status_code=404, detail="Image not found in database")
        
    file_path = image_data['file_path']
    # 論理削除されている画像、または元パスにない場合は data/trash/ 側も確認する
    if image_data.get('is_deleted') == 1 or not os.path.exists(file_path):
        trash_path = search_manager.db.get_trash_path(file_path)
        if os.path.exists(trash_path):
            return FileResponse(trash_path)

    # PC(ディスク)上にファイルが実在するか確認（移動・削除対策）
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found on disk")
        
    # 安全に画像データそのものをブラウザへ配達する
    return FileResponse(file_path)

@app.get("/thumbnail/{image_id}")
def get_thumbnail(image_id: int):
    """
    画像IDを受け取り、ローカルのサムネイルファイルパスを特定してブラウザに画像データを配達する
    """
    image_data = search_manager.db.get_image_by_id(image_id)
    
    # データベースにIDが登録されていない、またはサムネイルパスがない場合のエラー
    if not image_data or not image_data.get('thumbnail_path'):
        raise HTTPException(status_code=404, detail="Thumbnail not found in database")
        
    # PC(ディスク)上にサムネイルファイルが実在するか確認
    if not os.path.exists(image_data['thumbnail_path']):
        raise HTTPException(status_code=404, detail="Thumbnail file not found on disk")
        
    # 安全にサムネイル画像データをブラウザへ配達する（ブラウザキャッシュを有効化して一覧表示を高速化）
    return FileResponse(
        image_data['thumbnail_path'],
        headers={"Cache-Control": "public, max-age=86400"},
    )

@app.get("/search")
def search(
    q: str = "",
    sort: str = "score",
    order: str = "desc",
    favorite_only: bool = False,
    trash_only: bool = False,
    seed: Optional[int] = None,
):
    """
    検索クエリ(q)を受け取り、検索結果をJSONで返す
    sort: "score" | "date" | "newest" | "view_count" | "last_viewed" | "random"
    order: "desc" | "asc"
    """
    sort_dir = "asc" if order.lower() == "asc" else "desc"

    if not q.strip():
        # クエリが空なら全件検索 (SQLでソート)
        search_manager.last_matched_tags_map = {}
        cursor = search_manager.db.conn.cursor()
        deleted_flag = 1 if trash_only else 0
        query_sql = f"SELECT * FROM images WHERE is_deleted = {deleted_flag}"
        if favorite_only:
            query_sql += " AND is_favorite = 1"

        sql_dir = "ASC" if sort_dir == "asc" else "DESC"
        if sort == "view_count":
            query_sql += f" ORDER BY COALESCE(view_count, 0) {sql_dir}, file_mtime DESC"
        elif sort == "last_viewed":
            query_sql += f" ORDER BY COALESCE(last_viewed_at, 0) {sql_dir}, file_mtime DESC"
        else:
            # クエリ空欄時は score / date / newest ともに file_mtime でソート
            query_sql += f" ORDER BY file_mtime {sql_dir}"
            
        cursor.execute(query_sql)
        results = [dict(row) for row in cursor.fetchall()]
    else:
        # 検索が実行されたら、履歴としてDBに保存する
        try:
            # 絵柄タグが使われた場合、そのタグの使用時刻も最新に更新する
            style_match = re.search(r'style:([^\s|]+)', q)
            if style_match:
                style_name = search_manager.db.resolve_style_name(style_match.group(0)) # "style:xxx" の形を抽出・解決
                search_manager.db.update_style_usage(style_name)
        except Exception as e:
            print(f"履歴の保存に失敗しました: {e}")

        results = search_manager.search(q, sort_order=sort, sort_dir=sort_dir, trash_only=trash_only)
        search_manager.last_matched_tags_map = {
            img["id"]: img.get("matched_tags", [])
            for img in results
            if img.get("matched_tags")
        }

        # お気に入りのみフィルターがONの場合は絞り込む
        if favorite_only:
            results = [img for img in results if img.get("is_favorite") == 1]

    # ランダム表示が要求された場合はシャッフルする
    if sort == "random":
        if seed is not None:
            results.sort(key=lambda img: _random_order_key(seed, img["id"]))
        else:
            random.shuffle(results)

    # 検索結果からIDだけをすべて抽出し、表示用は最初の100件で切り出す
    all_ids = [img["id"] for img in results]
    initial_results = results[:100]

    return {
        "query": q,
        "total": len(all_ids),
        "all_ids": all_ids,
        "results": initial_results
    }

# IDリストから画像情報のみを取得するエンドポイント
@app.post("/images/batch")
def get_images_batch(request: BatchImageRequest):
    """
    IDのリストを受け取り、その画像データだけをDBから直接取得して返す
    """
    # SearchManagerが持っているdbインスタンスの新しいメソッドを呼び出す
    results = search_manager.db.get_images_by_ids(request.ids)
    matched_map = getattr(search_manager, "last_matched_tags_map", {})
    if matched_map:
        for row in results:
            if row["id"] in matched_map:
                row["matched_tags"] = matched_map[row["id"]]
    return {"results": results}

@app.post("/images/trash")
def trash_images(request: BatchImageRequest):
    """
    指定されたIDリストの画像を論理削除（data/trash/ へ移動）する
    """
    trashed_ids = search_manager.db.trash_images(request.ids)
    if trashed_ids:
        search_manager.tag_searcher.adjust_tag_counts(trashed_ids, delta=-1)
    return {"status": "success", "trashed_ids": trashed_ids}

@app.post("/images/restore")
def restore_images(request: BatchImageRequest):
    """
    指定されたIDリストの画像をゴミ箱から復元（data/images/ へ移動）する
    """
    restored_ids = search_manager.db.restore_images(request.ids)
    if restored_ids:
        search_manager.tag_searcher.adjust_tag_counts(restored_ids, delta=1)
    return {"status": "success", "restored_ids": restored_ids}

@app.get("/suggest")
def suggest(q: str):
    """
    サジェスト（入力補完）の候補をJSONで返す
    """
    suggestions = search_manager.get_suggestions(q)
    return {"query": q, "suggestions": suggestions}


@app.get("/similar-query/{image_id}")
def get_similar_query(image_id: int, use_neighbors: bool = False):
    """
    指定された画像IDから類似キャラ検索用のクエリを生成して返す。
    use_neighbors=True の場合は周囲（前後±3枚）の画像のタグも分析し、
    チャームポイント（共通する高IDFタグ）や髪色・目の色のブレを補完したクエリを返す。
    """
    return search_manager.build_similar_query(
        image_id=image_id, use_neighbors=use_neighbors
    )


@app.get("/tag-metadata")
def get_tag_metadata():
    """
    タグのカテゴリー辞書（大分類・小分類）およびDB内の各タグの出現件数を返す
    """
    return search_manager.get_tag_metadata()



@app.post("/favorite/{image_id}")
def toggle_favorite(image_id: int):
    """
    指定された画像のお気に入り状態を反転（0⇔1）させる
    """
    new_status = search_manager.db.toggle_favorite(image_id)
    
    # 変更後の状態をフロントエンドに返す
    return {"image_id": image_id, "is_favorite": new_status}


@app.post("/images/{image_id}/view")
def record_image_view(image_id: int):
    """
    指定された画像の閲覧回数を +1 し、最終閲覧日時を更新する
    （直近の閲覧から60秒以内の再閲覧は同一閲覧とみなして閲覧回数は増やさず、最終閲覧日時のみ更新する）
    """
    result = search_manager.db.record_image_view(image_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Image not found in database")
    return result



# フロントエンドから送られてくるJSONデータ（名前とクエリ）の型定義
class BookmarkCreate(BaseModel):
    name: str
    query: str


@app.post("/bookmark")
def save_bookmark(data: BookmarkCreate):
    """
    新しいブックマークを保存、または既存のブックマークを上書きする
    """
    search_manager.db.save_bookmark(data.name, data.query)
    return {"status": "success", "message": f"ブックマーク '{data.name}' を保存しました"}

@app.get("/bookmarks")
def get_bookmarks(filter_text: str = ""):
    """
    保存されているブックマークの一覧を取得する
    """
    bookmarks = search_manager.db.get_bookmarks(filter_text)
    return {"bookmarks": bookmarks}

@app.delete("/bookmark/{bookmark_id}")
def delete_bookmark(bookmark_id: int):
    """
    指定されたIDのブックマークを削除する
    """
    search_manager.db.delete_bookmark(bookmark_id)
    return {"status": "success", "message": "ブックマークを削除しました"}

@app.patch("/bookmark/{bookmark_id}/use")
def update_bookmark_usage(bookmark_id: int):
    """
    ブックマークが使用された時刻を現在時刻に更新する
    """
    search_manager.db.update_bookmark_usage(bookmark_id)
    return {"status": "success", "message": "使用時刻を更新しました"}

# サーバーモード状態取得エンドポイント
@app.get("/mode")
def get_server_mode():
    """
    現在のサーバーモード状態 ("light" | "starting" | "heavy") を返す
    """
    return search_manager.get_mode_status()

# サーバーモード切り替えエンドポイント
@app.post("/mode")
def switch_server_mode(data: ModeSwitchRequest):
    """
    軽量モード("light")と重量モード("heavy")を切り替える。
    heavy指定時はバックグラウンドで子プロセスを起動し即座に "starting" を返す（wait=True時は完了まで待機）。
    light指定時は子プロセスを即座に終了し、RAM・VRAMをOSへ100%解放する。
    """
    if data.mode not in ("light", "heavy"):
        raise HTTPException(status_code=400, detail="mode は 'light' または 'heavy' を指定してください")
    return search_manager.set_mode(data.mode, wait=data.wait)

# バックエンド設定の取得エンドポイント
@app.get("/settings")
def get_app_settings():
    """
    現在サーバーに適用されている設定値（重量モード自動停止時間など）を取得する
    """
    return search_manager.get_settings()

# バックエンド設定の更新エンドポイント
@app.post("/settings")
def update_app_settings(data: SettingsUpdateRequest):
    """
    サーバーの設定値を更新し、DBへ永続化する
    """
    return search_manager.update_settings(
        heavy_idle_timeout=data.heavy_idle_timeout,
        style_threshold=data.style_threshold,
    )

# 絵柄タグ作成用エンドポイント
@app.post("/style")
def create_style_tag(data: StyleTagCreate):
    """
    選択された画像IDのリストとタグ名を受け取り、重心ベクトルを計算して絵柄タグを保存する
    """
    if not search_manager.heavy_engine.is_heavy_ready:
        raise HTTPException(
            status_code=400,
            detail="軽量モードのため絵柄タグの作成は使用できません。重量モードに切り替えてください。",
        )

    # 1. 画像IDからファイルパスを取得する
    image_paths = []
    for img_id in data.image_ids:
        img_data = search_manager.db.get_image_by_id(img_id)
        if img_data and img_data.get('file_path'):
            image_paths.append(img_data['file_path'])
            
    if not image_paths:
        raise HTTPException(status_code=400, detail="有効な画像が選択されていません")
        
    # 重心ベクトルを子プロセス（HeavyWorker）で計算
    print(f"DEBUG: [{data.name}] を {len(image_paths)}枚の画像から計算します...")
    centroid = search_manager.heavy_engine.calculate_centroid(image_paths)
    
    if centroid is None:
        raise HTTPException(status_code=500, detail="絵柄の解析に失敗しました。画像がベクトル化されていない可能性があります。")
        
    # データベースに保存
    try:
        search_manager.db.save_style_tag(data.name, centroid)
        
        # 軽量モード用の検索キャッシュを作成
        # しきい値調整の下限(0.97)までキャッシュを保持しておくことで、軽量モード時も動的にしきい値変更を反映できるようにする
        print(f"DEBUG: [{data.name}] の検索キャッシュを構築中...")
        results = search_manager.heavy_engine.search_by_style_name(data.name, threshold=0.97, include_deleted=True)
        search_manager.db.save_style_cache(data.name, results)
        
        print(f"[{data.name}] の保存とキャッシュ構築が完了しました！")
        return {
            "status": "success", 
            "message": f"絵柄タグ '{data.name}' を作成しました"
        }
    except Exception as e:
        # すでに同じ名前のタグが存在する場合などのエラーハンドリング
        raise HTTPException(status_code=400, detail=f"保存に失敗しました: {str(e)}")

# 絵柄タグの削除用エンドポイント
@app.delete("/style/{style_id}")
def delete_style(style_id: int):
    """
    指定されたIDの絵柄タグを削除する
    """
    search_manager.db.delete_style_tag(style_id)
    return {"status": "success", "message": "絵柄タグを削除しました"}

# 重複画像の状況・グループ一覧取得エンドポイント
@app.get("/duplicates")
def get_duplicates(folder: Optional[str] = None):
    """
    重複画像のキャッシュ状況、フォルダ一覧、スキャン進捗、検出グループを返す
    """
    return duplicate_detector.get_duplicates_payload(search_manager.db, folder=folder)

# 重複画像の手動スキャン開始エンドポイント
@app.post("/duplicates/scan")
def scan_duplicates(data: DuplicateScanRequest):
    """
    未キャッシュ画像の知覚ハッシュ計算および重複検出をバックグラウンドで開始する
    """
    status = duplicate_detector.start_scan(folder=data.folder, force=data.force)
    return {"scan_status": status}

# 重複画像の個別削除（引き継ぎ付き論理削除）エンドポイント
@app.post("/duplicates/resolve")
def resolve_duplicate(data: DuplicateResolveRequest):
    """
    指定した重複画像をゴミ箱(data/trash/)へ移動する。
    merge_metadata=True の場合、削除側がお気に入りであれば残す側へ自動引き継ぎする。
    """
    result = search_manager.db.resolve_duplicate_image(
        trash_id=data.trash_id,
        keep_ids=data.keep_ids,
        merge_metadata=data.merge_metadata,
    )
    if not result["trashed"]:
        raise HTTPException(
            status_code=400,
            detail=result.get("error", "ゴミ箱への移動に失敗しました"),
        )
    return {"status": "success", **result}

# 重複画像の一括削除（一致度100%グループ等）エンドポイント
@app.post("/duplicates/resolve-batch")
def resolve_duplicates_batch(data: DuplicateResolveBatchRequest):
    """
    複数グループの重複画像を一括でゴミ箱(data/trash/)へ移動する。
    各グループで keep_id を残し、お気に入り状態を引き継いで trash_ids を論理削除する。
    """
    trashed_ids: List[int] = []
    inherited_favorite_count = 0
    failed: List[dict] = []

    for item in data.items:
        for trash_id in item.trash_ids:
            if trash_id == item.keep_id:
                continue
            res = search_manager.db.resolve_duplicate_image(
                trash_id=trash_id,
                keep_ids=[item.keep_id],
                merge_metadata=data.merge_metadata,
            )
            if res["trashed"]:
                trashed_ids.append(trash_id)
                if res.get("inherited_favorite"):
                    inherited_favorite_count += 1
            else:
                failed.append({
                    "id": trash_id,
                    "error": res.get("error", "移動に失敗しました"),
                })

    return {
        "status": "success",
        "trashed_ids": trashed_ids,
        "trashed_count": len(trashed_ids),
        "inherited_favorite_count": inherited_favorite_count,
        "failed": failed,
    }

# 重複候補を「重複ではない」として除外登録するエンドポイント
@app.post("/duplicates/ignore")
def ignore_duplicate_group(data: DuplicateIgnoreRequest):
    """
    指定された画像ID群を「重複ではない」ペアとして記録し、今後の重複一覧から除外する
    """
    if len(data.image_ids) < 2:
        raise HTTPException(status_code=400, detail="除外するには2枚以上の画像IDが必要です")
    pair_count = search_manager.db.add_ignored_duplicate_pairs(data.image_ids)
    return {"status": "success", "ignored_pair_count": pair_count}

if __name__ == "__main__":
    import os
    import uvicorn
    from dotenv import load_dotenv

    # .env ファイルを読み込む
    load_dotenv()
    
    # API_HOST と API_PORT を取得
    host = os.getenv("API_HOST", "127.0.0.1")
    port = int(os.getenv("API_PORT", 8715))
    
    # uvicorn を起動
    uvicorn.run(app, host=host, port=port)
