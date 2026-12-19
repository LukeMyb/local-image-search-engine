import sqlite3
import os
import shutil
import json
import time
from pathlib import Path
import numpy as np
from core.text_utils import normalize_kana

# 同一画像の短時間内の再閲覧を1閲覧として扱うクールダウン時間（秒）
VIEW_COUNT_COOLDOWN_SECONDS = 60.0

class ImageDatabase:
    def __init__(self, db_path="data/db/index.db"):
        #データベースへの接続と初期化
        os.makedirs(os.path.dirname(db_path), exist_ok=True) #dbの存在を確認(無ければ生成)

        # FastAPIからのマルチスレッドアクセスやバッチ並列実行を許可し、ロック待機時間とWALモードを設定
        self.conn = sqlite3.connect(db_path, check_same_thread=False, timeout=60.0)
        self.conn.execute("PRAGMA journal_mode=WAL;")

        self.conn.row_factory = sqlite3.Row #tupleをdictのように扱えるようになる
        self._create_tables()

    def _create_tables(self):
        #テーブルと検索高速化のためのインデックスを作成
        cursor = self.conn.cursor() #SQLを送る窓口を作成
        
        #file_mtime: ファイルの保存日時（小数点を含むUnix時刻・REAL型）。新着順ソートなどに使用
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_path TEXT UNIQUE NOT NULL,
                file_mtime REAL NOT NULL,
                thumbnail_path TEXT,
                tags_combined TEXT,
                tag_scores TEXT,
                is_thumbnail_created INTEGER DEFAULT 0,
                is_processed_vector INTEGER DEFAULT 0,
                is_processed_tag INTEGER DEFAULT 0,
                is_favorite INTEGER DEFAULT 0,
                is_deleted INTEGER DEFAULT 0,
                phash TEXT,
                width INTEGER,
                height INTEGER,
                file_size INTEGER,
                is_hashed INTEGER DEFAULT 0,
                view_count INTEGER DEFAULT 0,
                last_viewed_at REAL
            )
        ''')

        # 既存DBへの自動マイグレーション（不足カラムが存在する場合は追加）
        cursor.execute('PRAGMA table_info(images)')
        existing_columns = [row['name'] for row in cursor.fetchall()]
        migration_columns = [
            ('is_deleted', 'INTEGER DEFAULT 0'),
            ('phash', 'TEXT'),
            ('width', 'INTEGER'),
            ('height', 'INTEGER'),
            ('file_size', 'INTEGER'),
            ('is_hashed', 'INTEGER DEFAULT 0'),
            ('view_count', 'INTEGER DEFAULT 0'),
            ('last_viewed_at', 'REAL'),
        ]
        for col_name, col_def in migration_columns:
            if col_name not in existing_columns:
                cursor.execute(f'ALTER TABLE images ADD COLUMN {col_name} {col_def}')

        #未処理画像を瞬時に見つけるためのインデックス
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_unprocessed_thumb ON images(is_thumbnail_created)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_unprocessed_vector ON images(is_processed_vector)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_unprocessed_tag ON images(is_processed_tag)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_is_deleted ON images(is_deleted)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_unhashed ON images(is_hashed)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_view_count ON images(view_count)')

        # ---------------------------------------------------------
        # FTS5（全文検索）用の仮想テーブルと自動同期ロジック
        # ---------------------------------------------------------
        
        # 1. 検索専用の仮想テーブル（インデックス）を作成
        # tokenize="unicode61" を指定することで、記号やスペース区切りの単語を正確に分割して索引化できる
        cursor.execute('''
            CREATE VIRTUAL TABLE IF NOT EXISTS images_fts USING fts5(
                id UNINDEXED, -- 画像ID（検索対象ではないが、大元のデータと紐付けるために必要）
                tags_combined, -- 検索対象となるタグ文字列
                tokenize="unicode61"
            )
        ''')

        # 2. 既存データの自動移行（初回のみ実行される）
        # imagesテーブルにはタグがあるのに、FTS5テーブルにはまだ入っていないデータを一括で流し込む
        cursor.execute('''
            INSERT INTO images_fts (id, tags_combined)
            SELECT id, tags_combined FROM images 
            WHERE tags_combined IS NOT NULL 
              AND tags_combined != ''
              AND id NOT IN (SELECT id FROM images_fts)
        ''')

        # 3. 今後、新しいタグが保存された時の自動同期トリガー
        # tagger.pyがタグを保存（UPDATE）した瞬間に、この処理が自動で発火する
        cursor.execute('''
            CREATE TRIGGER IF NOT EXISTS trg_images_update_tags
            AFTER UPDATE OF tags_combined ON images
            WHEN NEW.tags_combined IS NOT NULL AND NEW.tags_combined != ''
            BEGIN
                -- 一旦古いデータを消してから新しいデータを入れる（重複防止）
                DELETE FROM images_fts WHERE id = OLD.id;
                INSERT INTO images_fts(id, tags_combined) VALUES (NEW.id, NEW.tags_combined);
            END;
        ''')
        
        # 4. 画像の削除時にFTS5からも消すトリガー（整合性を保つため）
        cursor.execute('''
            CREATE TRIGGER IF NOT EXISTS trg_images_delete
            AFTER DELETE ON images
            BEGIN
                DELETE FROM images_fts WHERE id = OLD.id;
            END;
        ''')

        # ブックマーク（保存済みクエリ）管理用のテーブル
        # nameをUNIQUEにして名前の重複を禁止する
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_saved_queries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                query TEXT NOT NULL,
                last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # 絵柄タグの重心ベクトル(1920次元のfloat32)はBLOB型で保存する
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS style_tags (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                vector_data BLOB NOT NULL,
                last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # 絵柄検索の軽量化のためのキャッシュテーブル
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS style_cache (
                style_name TEXT NOT NULL,
                image_id INTEGER NOT NULL,
                score REAL NOT NULL,
                PRIMARY KEY (style_name, image_id)
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_style_cache_name ON style_cache(style_name)')

        # 翻訳キャッシュ用のテーブルとインデックス
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS translation_cache (
                jp_text TEXT PRIMARY KEY,
                en_text TEXT
            )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_jp_text ON translation_cache(jp_text)')

        # 重量モードのタグ展開結果（CLIPベクトル検索・前方一致で展開された {tag: score}）キャッシュ用テーブル
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS tag_expansion_cache (
                query_key TEXT PRIMARY KEY,
                tags_json TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # アプリ設定保存用のKey-Valueテーブル
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        ''')

        # 重複検出から除外する画像ペア（表情差分など意図的に両方残すペア）
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS duplicate_ignored_pairs (
                image_id_a INTEGER NOT NULL,
                image_id_b INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (image_id_a, image_id_b)
            )
        ''')
        
        self.conn.commit()

    def register_images(self, file_data_list):
        #スキャンした画像のパスと保存日時を一括登録
        #file_data_list: [(file_path, file_mtime), (file_path, file_mtime), ...] の形式
        cursor = self.conn.cursor()
        #INSERT OR IGNOREで、新しい画像がフォルダに追加された時だけ登録(重複回避)
        cursor.executemany(
            'INSERT OR IGNORE INTO images (file_path, file_mtime) VALUES (?, ?)',
            file_data_list
        )
        self.conn.commit()

    def get_unprocessed_images(self, target_column):
        #指定した処理がまだ終わっていない画像（未削除のみ）を取得
        #例: target_column = 'is_processed_vector'
        cursor = self.conn.cursor()
        cursor.execute(f'SELECT id, file_path FROM images WHERE {target_column} = 0 AND is_deleted = 0 ORDER BY id')
        return cursor.fetchall()

    def update_thumbnail_status(self, image_id, thumbnail_path):
        #サムネイル生成完了の記録
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE images 
            SET thumbnail_path = ?, is_thumbnail_created = 1 
            WHERE id = ?
        ''', (thumbnail_path, image_id))
        self.conn.commit()

    def update_vector_status(self, image_id):
        #絵柄ベクトル（VGG16/AdaIN）解析完了の記録
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE images 
            SET is_processed_vector = 1 
            WHERE id = ?
        ''', (image_id,))
        self.conn.commit()

    def update_tags(self, image_id, tags_combined):
        #タガー解析完了と統合タグの記録
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE images 
            SET tags_combined = ?, is_processed_tag = 1 
            WHERE id = ?
        ''', (tags_combined, image_id))
        self.conn.commit()

    # アンサンブルタグ付け（ConvNeXt + MOAT）の結果を保存するメソッド
    def update_tags_with_scores(self, image_id, tags_combined, tag_scores_dict):
        """
        統合されたタグ名（検索用）と、信頼度スコア（ロジック計算用）を同時に保存する。
        tag_scores_dict は辞書型を受け取り、JSON文字列に変換して保存する。
        """
        cursor = self.conn.cursor()
        
        # 辞書をJSON文字列に変換
        scores_json = json.dumps(tag_scores_dict)
        
        cursor.execute('''
            UPDATE images 
            SET tags_combined = ?, tag_scores = ?, is_processed_tag = 1 
            WHERE id = ?
        ''', (tags_combined, scores_json, image_id))
        self.conn.commit()

    # お気に入りの状態を反転（0⇔1）させる関数
    def toggle_favorite(self, image_id):
        cursor = self.conn.cursor()
        # 現在の状態を取得
        cursor.execute("SELECT is_favorite FROM images WHERE id = ?", (image_id,))
        row = cursor.fetchone()
        
        new_status = 0
        if row:
            # 現在が0なら1に、1なら0に反転させる（row[0]で値を取得）
            current_status = row[0]
            new_status = 1 if current_status == 0 else 0
            
            # データベースを更新
            cursor.execute('''
                UPDATE images 
                SET is_favorite = ? 
                WHERE id = ?
            ''', (new_status, image_id))
            self.conn.commit()
            
        # 切り替え後の状態（1か0）をUI側に返す
        return new_status

    def record_image_view(
        self,
        image_id: int,
        cooldown_seconds: float = VIEW_COUNT_COOLDOWN_SECONDS,
    ) -> dict | None:
        """
        指定された画像の閲覧を記録し、最終閲覧日時（Unix時刻）を更新して結果を返す。
        直前の最終閲覧日時から cooldown_seconds（デフォルト60秒）以内の再閲覧であれば
        閲覧回数は加算せず（同一閲覧扱い）、最終閲覧日時のみ更新する。
        該当画像が存在しない場合は None を返す。
        """
        now = time.time()
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT view_count FROM images WHERE id = ?",
            (image_id,),
        )
        prev_row = cursor.fetchone()
        if not prev_row:
            return None
        prev_view_count = int(prev_row["view_count"] or 0)

        cursor.execute(
            '''
            UPDATE images
            SET view_count = CASE
                    WHEN COALESCE(view_count, 0) > 0
                         AND last_viewed_at IS NOT NULL
                         AND (? - last_viewed_at) >= 0
                         AND (? - last_viewed_at) < ?
                    THEN COALESCE(view_count, 0)
                    ELSE COALESCE(view_count, 0) + 1
                END,
                last_viewed_at = ?
            WHERE id = ?
            ''',
            (now, now, cooldown_seconds, now, image_id),
        )
        if cursor.rowcount == 0:
            return None
        self.conn.commit()

        cursor.execute(
            "SELECT view_count, last_viewed_at FROM images WHERE id = ?",
            (image_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        next_view_count = int(row["view_count"] or 0)
        return {
            "image_id": image_id,
            "view_count": next_view_count,
            "last_viewed_at": row["last_viewed_at"],
            "incremented": next_view_count > prev_view_count,
        }

    def close(self):
        #安全に接続を閉じる
        self.conn.close()

    def get_image_by_id(self, image_id):
        #指定されたIDの画像データを取得します
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM images WHERE id = ?", (image_id,))
        row = cursor.fetchone()
        return dict(row) if row else None


    # -----ブックマーク関連メソッド-----

    def get_bookmark_by_name(self, name):
        """名前でブックマークを取得（UI側での上書き確認ポップアップ判定用）"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM user_saved_queries WHERE name = ?', (name,))
        row = cursor.fetchone()
        return dict(row) if row else None

    def save_bookmark(self, name, query):
        """ブックマークの保存（重複時は上書き、新規時は挿入）"""
        cursor = self.conn.cursor()
        # すでに同じ名前が存在するか確認
        cursor.execute('SELECT id FROM user_saved_queries WHERE name = ?', (name,))
        row = cursor.fetchone()
        
        if row:
            # 既存なら UPDATE (IDを維持しつつ、クエリと時刻を更新)
            cursor.execute('''
                UPDATE user_saved_queries 
                SET query = ?, last_used_at = CURRENT_TIMESTAMP 
                WHERE name = ?
            ''', (query, name))
        else:
            # 新規なら INSERT
            cursor.execute('''
                INSERT INTO user_saved_queries (name, query) 
                VALUES (?, ?)
            ''', (name, query))
        self.conn.commit()

    def get_bookmarks(self, filter_text=""):
        """ブックマーク一覧の取得（フィルターの有無でソート順を動的に変更、ひらがな・カタカナを同一視）"""
        cursor = self.conn.cursor()
        if not filter_text:
            # フィルター空欄：直近で使ったもの（履歴順）
            cursor.execute('SELECT * FROM user_saved_queries ORDER BY last_used_at DESC')
            return [dict(row) for row in cursor.fetchall()]

        # フィルター入力あり：探しやすさ重視（名前順）
        cursor.execute('SELECT * FROM user_saved_queries ORDER BY name ASC')
        norm_filter = normalize_kana(filter_text)
        return [
            dict(row)
            for row in cursor.fetchall()
            if norm_filter in normalize_kana(row['name'])
        ]

    def update_bookmark_usage(self, bookmark_id):
        """ブックマーク使用時に呼び出し、使用時刻を最新に更新する"""
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE user_saved_queries 
            SET last_used_at = CURRENT_TIMESTAMP 
            WHERE id = ?
        ''', (bookmark_id,))
        self.conn.commit()

    def delete_bookmark(self, bookmark_id):
        """ブックマークの削除"""
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM user_saved_queries WHERE id = ?', (bookmark_id,))
        self.conn.commit()

    # ----- 絵柄（スタイル）タグ関連メソッド -----

    def save_style_tag(self, name, vector):
        """絵柄タグの重心ベクトルを保存（重複時は上書き）"""
        cursor = self.conn.cursor()
        
        # NumPy配列をバイナリ(BLOB)に変換
        vector_bytes = vector.astype(np.float32).tobytes()
        
        cursor.execute('SELECT id FROM style_tags WHERE name = ?', (name,))
        row = cursor.fetchone()
        
        if row:
            # 既存なら UPDATE
            cursor.execute('''
                UPDATE style_tags 
                SET vector_data = ?, last_used_at = CURRENT_TIMESTAMP 
                WHERE name = ?
            ''', (vector_bytes, name))
        else:
            # 新規なら INSERT
            cursor.execute('''
                INSERT INTO style_tags (name, vector_data) 
                VALUES (?, ?)
            ''', (name, vector_bytes))
        self.conn.commit()

    def get_style_vector(self, name):
        """名前から絵柄タグの重心ベクトルを取得し、NumPy配列に戻す"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT vector_data FROM style_tags WHERE name = ?', (name,))
        row = cursor.fetchone()
        
        if row:
            # BLOBからNumPy配列に復元
            vector = np.frombuffer(row['vector_data'], dtype=np.float32)
            # FAISSで扱いやすいように次元を (1, 1920) に整形して返す
            return vector.reshape(1, -1)
        return None

    def get_all_styles(self):
        """保存されている絵柄タグの一覧を取得（UI表示用）"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT id, name, last_used_at FROM style_tags ORDER BY last_used_at DESC')
        return [dict(row) for row in cursor.fetchall()]

    def resolve_style_name(self, name: str) -> str:
        """
        指定された絵柄タグ名をDB上の正式名に解決する（完全一致優先、なければひらがな・カタカナ・大文字小文字を同一視して照合）
        """
        cursor = self.conn.cursor()
        cursor.execute('SELECT name FROM style_tags WHERE name = ?', (name,))
        row = cursor.fetchone()
        if row:
            return row['name']

        norm_target = normalize_kana(name)
        cursor.execute('SELECT name FROM style_tags')
        for r in cursor.fetchall():
            if normalize_kana(r['name']) == norm_target:
                return r['name']
        return name

    def delete_style_tag(self, style_id):
        """絵柄タグの削除"""
        cursor = self.conn.cursor()
        # 名前を取得してキャッシュも削除する
        cursor.execute('SELECT name FROM style_tags WHERE id = ?', (style_id,))
        row = cursor.fetchone()
        if row:
            style_name = row['name']
            cursor.execute('DELETE FROM style_cache WHERE style_name = ?', (style_name,))
            
        cursor.execute('DELETE FROM style_tags WHERE id = ?', (style_id,))
        self.conn.commit()
        
    def update_style_usage(self, name):
        """検索実行時に呼び出し、使用時刻を最新に更新する"""
        cursor = self.conn.cursor()
        cursor.execute('''
            UPDATE style_tags 
            SET last_used_at = CURRENT_TIMESTAMP 
            WHERE name = ?
        ''', (name,))
        self.conn.commit()

    def save_style_cache(self, style_name, results_list):
        """絵柄タグの検索結果（キャッシュ）を保存する"""
        cursor = self.conn.cursor()
        # 古いキャッシュを削除
        cursor.execute('DELETE FROM style_cache WHERE style_name = ?', (style_name,))
        
        # 新しいキャッシュを一括保存
        if results_list:
            # results_list は [{'id': 123, 'match_score': 0.99}, ...] の想定
            data_to_insert = [(style_name, res['id'], res['match_score']) for res in results_list]
            cursor.executemany('''
                INSERT INTO style_cache (style_name, image_id, score)
                VALUES (?, ?, ?)
            ''', data_to_insert)
        self.conn.commit()

    def get_style_cache(self, style_name, min_score: float | None = None):
        """保存された絵柄タグの検索結果（キャッシュ）を辞書として取得する"""
        cursor = self.conn.cursor()
        if min_score is not None:
            cursor.execute(
                'SELECT image_id, score FROM style_cache WHERE style_name = ? AND score >= ?',
                (style_name, min_score),
            )
        else:
            cursor.execute('SELECT image_id, score FROM style_cache WHERE style_name = ?', (style_name,))
        rows = cursor.fetchall()
        # {image_id: score} の辞書を返す
        return {row['image_id']: row['score'] for row in rows}

    def has_style_cache(self, style_name: str) -> bool:
        """指定した絵柄タグのキャッシュがDB内に1件以上存在するか確認する"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT 1 FROM style_cache WHERE style_name = ? LIMIT 1', (style_name,))
        return cursor.fetchone() is not None

    def ensure_style_cache_min_threshold(
        self,
        style_name: str,
        min_threshold: float = 0.97,
        faiss_index_path: str = "data/faiss/style.index",
    ) -> bool:
        """
        指定した絵柄タグのキャッシュが旧仕様（0.98以上のみ）または未作成の場合に、
        FAISSインデックスから min_threshold（0.97）以上のスコアを一括抽出して style_cache を更新する
        """
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT COUNT(*), MIN(score) FROM style_cache WHERE style_name = ?",
            (style_name,),
        )
        row = cursor.fetchone()
        count = row[0] if row else 0
        min_score = row[1] if row else None

        # すでに min_threshold 付近（0.979未満）のデータが含まれている場合は再構築不要
        if count > 0 and min_score is not None and min_score < 0.979:
            return True

        query_vector = self.get_style_vector(style_name)
        if query_vector is None or not os.path.exists(faiss_index_path):
            return count > 0

        try:
            import faiss

            index = faiss.read_index(str(faiss_index_path))
            if index.ntotal == 0:
                return count > 0

            faiss.normalize_L2(query_vector)
            distances, indices = index.search(query_vector, index.ntotal)

            results_list = []
            for d, idx in zip(distances[0], indices[0]):
                if idx == -1:
                    continue
                score = float(d)
                if score >= min_threshold:
                    results_list.append({"id": int(idx), "match_score": score})

            self.save_style_cache(style_name, results_list)
            del index
            print(
                f"  [StyleCache] '{style_name}' のキャッシュを threshold>={min_threshold} ({len(results_list)}件) に更新しました。"
            )
            return True
        except Exception as e:
            print(f"  [StyleCache] キャッシュ更新エラー ({style_name}): {e}")
            return count > 0

    # ----- 翻訳キャッシュ関連メソッド -----

    # 翻訳キャッシュ取得（完全一致 -> ひらがな・カタカナ正規化一致）
    def get_cached_translation(self, jp_text):
        cursor = self.conn.cursor()
        cursor.execute("SELECT en_text FROM translation_cache WHERE jp_text = ?", (jp_text,))
        row = cursor.fetchone()
        if row:
            return row['en_text']

        norm_target = normalize_kana(jp_text)
        if norm_target != jp_text:
            cursor.execute("SELECT en_text FROM translation_cache WHERE jp_text = ?", (norm_target,))
            row = cursor.fetchone()
            if row:
                return row['en_text']

        cursor.execute("SELECT jp_text, en_text FROM translation_cache")
        for r in cursor.fetchall():
            if normalize_kana(r['jp_text']) == norm_target:
                return r['en_text']
        return None

    # 翻訳キャッシュ保存
    def save_translation_to_cache(self, jp_text, en_text):
        cursor = self.conn.cursor()
        cursor.execute("INSERT OR REPLACE INTO translation_cache (jp_text, en_text) VALUES (?, ?)", (jp_text, en_text))
        self.conn.commit()

    # ----- タグ展開結果キャッシュ関連メソッド -----

    def get_cached_tag_expansion(self, query_text: str) -> dict[str, float] | None:
        """
        重量モードで展開されたタグマップ {tag: score} をキャッシュから取得する。
        ひらがな・カタカナ・大文字小文字の違いを吸収して照合する。
        """
        norm_key = normalize_kana(query_text.strip()).replace(" ", "_")
        if not norm_key:
            return None

        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT tags_json FROM tag_expansion_cache WHERE query_key = ?",
            (norm_key,),
        )
        row = cursor.fetchone()
        if not row:
            return None

        try:
            data = json.loads(row["tags_json"])
            if isinstance(data, dict) and data:
                return {str(k): float(v) for k, v in data.items()}
        except (json.JSONDecodeError, TypeError, ValueError):
            return None
        return None

    def save_tag_expansion_to_cache(self, query_text: str, tags_map: dict[str, float]):
        """重量モードで展開されたタグマップ {tag: score} をDBに保存する"""
        if not query_text or not tags_map:
            return
        norm_key = normalize_kana(query_text.strip()).replace(" ", "_")
        if not norm_key:
            return
        tags_json = json.dumps(tags_map, ensure_ascii=False)
        cursor = self.conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO tag_expansion_cache (query_key, tags_json, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            """,
            (norm_key, tags_json),
        )
        self.conn.commit()

    # ----- アプリ設定（Key-Value）関連メソッド -----

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """設定キーに対応する値を取得する（未設定時はdefaultを返す）"""
        cursor = self.conn.cursor()
        cursor.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        """設定キーと値を保存（または上書き更新）する"""
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
            (key, str(value)),
        )
        self.conn.commit()

    # ----- クエリキャッシュ関連メソッド -----

    # 検索履歴を保存するメソッド
    def save_search_history(self, query):
        """最新の検索クエリを1件だけ保存する"""
        cursor = self.conn.cursor()
        # 常に最新の1件だけにするため、既存の履歴を削除してから挿入
        cursor.execute("DELETE FROM search_history")
        cursor.execute("INSERT INTO search_history (query) VALUES (?)", (query,))
        self.conn.commit()

    # 前回のクエリを取得するメソッド
    def get_last_query(self):
        """前回の検索クエリを取得する"""
        cursor = self.conn.cursor()
        cursor.execute("SELECT query FROM search_history ORDER BY executed_at DESC LIMIT 1")
        row = cursor.fetchone()
        return row['query'] if row else ""

    # 無限スクロール用 - 複数IDから画像データを一括取得するメソッド

    def get_images_by_ids(self, image_ids: list[int]):
        """
        指定されたIDリストから画像データを取得し、要求されたIDの順序を維持して返す
        """
        if not image_ids:
            return []
        
        cursor = self.conn.cursor()
        # プレースホルダー (?, ?, ?) を作成
        placeholders = ','.join(['?'] * len(image_ids))
        
        # 既存の検索処理に合わせてすべてのカラム(*)を取得
        query = f"SELECT * FROM images WHERE id IN ({placeholders})"
        cursor.execute(query, image_ids)
        rows = cursor.fetchall()
        
        # SQLiteの IN 句は順序を保証しないため、Python側で元の image_ids の順序に並べ直す
        result_dict = {row['id']: dict(row) for row in rows}
        sorted_results = [result_dict[img_id] for img_id in image_ids if img_id in result_dict]
        
        return sorted_results

    # ----- 論理削除（ゴミ箱移動）・復元関連メソッド -----

    def get_trash_path(self, file_path: str) -> str:
        """
        元画像のパス（例: data/images/202409/xxx.jpg）から、
        ディレクトリ階層を維持したゴミ箱パス（例: data/trash/202409/xxx.jpg）を返す
        """
        src_path = Path(file_path)
        try:
            rel_to_images = src_path.relative_to("data/images")
        except ValueError:
            # 万が一 data/images 配下でないパス形式の場合は親フォルダ名＋ファイル名で階層を維持
            rel_to_images = Path(src_path.parent.name) / src_path.name
        return (Path("data/trash") / rel_to_images).as_posix()

    def trash_images(self, image_ids: list[int]) -> list[int]:
        """
        指定されたIDリストの元画像を data/trash/ に階層維持で移動し、
        DBの is_deleted フラグを 1 に更新する（サムネイルとDB解析データは温存）
        ※ お気に入り（is_favorite = 1）の画像は保護のためゴミ箱へ移動しない
        """
        if not image_ids:
            return []

        cursor = self.conn.cursor()
        placeholders = ','.join(['?'] * len(image_ids))
        cursor.execute(f"SELECT id, file_path, is_deleted, is_favorite FROM images WHERE id IN ({placeholders})", image_ids)
        rows = cursor.fetchall()

        trashed_ids = []
        for row in rows:
            if row['is_favorite'] == 1:
                continue
            img_id = row['id']
            src_path = Path(row['file_path'])
            dst_path = Path(self.get_trash_path(row['file_path']))

            try:
                if src_path.exists():
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src_path), str(dst_path))

                if dst_path.exists():
                    cursor.execute("UPDATE images SET is_deleted = 1 WHERE id = ?", (img_id,))
                    trashed_ids.append(img_id)
                else:
                    print(f"警告: 移動対象のファイルが見つかりません (id={img_id}, path={src_path})")
            except Exception as e:
                print(f"論理削除エラー (id={img_id}): {e}")

        self.conn.commit()
        return trashed_ids

    def restore_images(self, image_ids: list[int]) -> list[int]:
        """
        指定されたIDリストの元画像を data/trash/ から data/images/ の元の階層に戻し、
        DBの is_deleted フラグを 0 に更新する
        """
        if not image_ids:
            return []

        cursor = self.conn.cursor()
        placeholders = ','.join(['?'] * len(image_ids))
        cursor.execute(f"SELECT id, file_path, is_deleted FROM images WHERE id IN ({placeholders})", image_ids)
        rows = cursor.fetchall()

        restored_ids = []
        for row in rows:
            img_id = row['id']
            dst_path = Path(row['file_path'])
            src_path = Path(self.get_trash_path(row['file_path']))

            try:
                if src_path.exists():
                    dst_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src_path), str(dst_path))
                    # 移動後に data/trash/ 側のサブフォルダが空になったら片付ける
                    try:
                        if src_path.parent != Path("data/trash") and not any(src_path.parent.iterdir()):
                            src_path.parent.rmdir()
                    except OSError:
                        pass

                if dst_path.exists():
                    cursor.execute("UPDATE images SET is_deleted = 0 WHERE id = ?", (img_id,))
                    restored_ids.append(img_id)
                else:
                    print(f"警告: 復元対象のファイルが見つかりません (id={img_id}, trash_path={src_path})")
            except Exception as e:
                print(f"復元エラー (id={img_id}): {e}")

        self.conn.commit()
        return restored_ids

    def purge_images(self, image_ids: list[int], faiss_index_path: str = "data/faiss/style.index") -> int:
        """
        data/images/ にも data/trash/ にも存在しない画像（完全削除対象）の
        サムネイルファイル・DBレコード（images / images_fts / style_cache）・FAISSベクトルを一括消去する
        """
        if not image_ids:
            return 0

        cursor = self.conn.cursor()
        chunk_size = 900
        deleted_thumb_count = 0

        for i in range(0, len(image_ids), chunk_size):
            chunk = image_ids[i:i + chunk_size]
            placeholders = ','.join(['?'] * len(chunk))

            # 1. サムネイルのパスを取得してディスクから消去
            cursor.execute(f"SELECT id, thumbnail_path FROM images WHERE id IN ({placeholders})", chunk)
            rows = cursor.fetchall()
            for row in rows:
                thumb_str = row['thumbnail_path']
                if thumb_str:
                    thumb_path = Path(thumb_str)
                    try:
                        if thumb_path.exists():
                            thumb_path.unlink()
                            deleted_thumb_count += 1
                        if thumb_path.parent.exists() and thumb_path.parent != Path("data/thumbnails") and not any(thumb_path.parent.iterdir()):
                            thumb_path.parent.rmdir()
                    except OSError as e:
                        print(f"サムネイル削除エラー ({thumb_path}): {e}")

            # 2. style_cache と images（トリガーで images_fts も自動削除）からレコードを削除
            cursor.execute(f"DELETE FROM style_cache WHERE image_id IN ({placeholders})", chunk)
            cursor.execute(f"DELETE FROM images WHERE id IN ({placeholders})", chunk)

        self.conn.commit()

        # 3. FAISSインデックスから該当ID群を削除
        if os.path.exists(faiss_index_path):
            try:
                import faiss
                index = faiss.read_index(str(faiss_index_path))
                ids_array = np.array(image_ids, dtype=np.int64)
                removed_vecs = index.remove_ids(ids_array)
                if removed_vecs > 0:
                    faiss.write_index(index, str(faiss_index_path))
                print(f"  [FAISS] {removed_vecs}件の絵柄ベクトルをインデックスから削除しました。")
            except Exception as e:
                print(f"  [FAISS] インデックスからのID削除中にエラーが発生しました: {e}")

        print(f"  [完全削除] DBレコード: {len(image_ids)}件, サムネイル: {deleted_thumb_count}枚 を消去しました。")
        return len(image_ids)

    def empty_trash(self, faiss_index_path: str = "data/faiss/style.index") -> int:
        """
        ゴミ箱(is_deleted = 1)に入っている全ての画像について、
        data/trash/ 内の元画像ファイル・サムネイル・DBレコード・FAISSベクトルを一括で完全削除する
        """
        cursor = self.conn.cursor()
        cursor.execute("SELECT id, file_path FROM images WHERE is_deleted = 1")
        rows = cursor.fetchall()
        if not rows:
            print("ゴミ箱は空です（削除対象はありません）。")
            return 0

        ids_to_purge = []
        deleted_file_count = 0
        for row in rows:
            ids_to_purge.append(row['id'])
            trash_path = Path(self.get_trash_path(row['file_path']))
            try:
                if trash_path.exists():
                    trash_path.unlink()
                    deleted_file_count += 1
                if trash_path.parent.exists() and trash_path.parent != Path("data/trash") and not any(trash_path.parent.iterdir()):
                    trash_path.parent.rmdir()
            except OSError as e:
                print(f"ゴミ箱ファイル削除エラー ({trash_path}): {e}")

        print(f"  [ゴミ箱を空にする] data/trash/ から元画像 {deleted_file_count}枚 を消去しました。")
        return self.purge_images(ids_to_purge, faiss_index_path=faiss_index_path)

    def sync_filesystem_states(
        self,
        active_paths: set[str] | None = None,
        images_dir: str = "data/images",
        faiss_index_path: str = "data/faiss/style.index",
    ):
        """
        DB内の全レコードとディスク上の実在ファイル（data/images および data/trash）を照合し、
        以下の3状態を自動同期する（アプリ起動時および index.py 実行時に呼ばれる）：
          状態① data/images に実在する -> is_deleted = 0（以前1なら自動復元）
          状態② data/trash  に実在する -> is_deleted = 1（以前0なら論理削除に更新）
          状態③ どちらにも存在しない   -> 完全削除（サムネイル・DB・FAISSから自動消去）
        """
        if active_paths is None:
            if not os.path.exists(images_dir):
                return
            active_paths = set()
            for root, _, files in os.walk(images_dir):
                for f in files:
                    active_paths.add(os.path.join(root, f).replace("\\", "/"))

        cursor = self.conn.cursor()
        cursor.execute("SELECT id, file_path, is_deleted FROM images")
        rows = cursor.fetchall()
        if not rows:
            return

        restored_ids = []
        trashed_ids = []
        purged_ids = []

        for row in rows:
            img_id = row['id']
            file_path = row['file_path']
            is_deleted = row['is_deleted']

            if file_path in active_paths:
                # 状態①: data/images に存在する
                if is_deleted == 1:
                    restored_ids.append(img_id)
            else:
                # data/images に無い場合、data/trash 側にあるか確認
                trash_path = Path(self.get_trash_path(file_path))
                if trash_path.exists():
                    # 状態②: data/trash に存在する
                    if is_deleted == 0:
                        trashed_ids.append(img_id)
                else:
                    # 状態③: data/images にも data/trash にも存在しない（完全削除対象）
                    purged_ids.append(img_id)

        chunk_size = 900
        if restored_ids:
            for i in range(0, len(restored_ids), chunk_size):
                chunk = restored_ids[i:i + chunk_size]
                placeholders = ','.join(['?'] * len(chunk))
                cursor.execute(f"UPDATE images SET is_deleted = 0 WHERE id IN ({placeholders})", chunk)
            self.conn.commit()
            print(f"  -> [自動復元] data/images に戻された {len(restored_ids)}件 の画像を復元しました（再計算なし）。")

        if trashed_ids:
            for i in range(0, len(trashed_ids), chunk_size):
                chunk = trashed_ids[i:i + chunk_size]
                placeholders = ','.join(['?'] * len(chunk))
                cursor.execute(f"UPDATE images SET is_deleted = 1 WHERE id IN ({placeholders})", chunk)
            self.conn.commit()
            print(f"  -> [自動論理削除] data/trash に移動された {len(trashed_ids)}件 の画像をゴミ箱状態に更新しました。")

        if purged_ids:
            print(f"  -> [ゴースト・完全削除検知] どちらのフォルダにも存在しない {len(purged_ids)}件 のデータをクリーンアップします...")
            self.purge_images(purged_ids, faiss_index_path=faiss_index_path)

        # data/trash 内の空になったサブフォルダがあれば掃除する
        trash_root = Path("data/trash")
        if trash_root.exists():
            for sub in sorted(trash_root.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                if sub.is_dir():
                    try:
                        if not any(sub.iterdir()):
                            sub.rmdir()
                    except OSError:
                        pass

        if not restored_ids and not trashed_ids and not purged_ids:
            print("  -> [3状態同期] ゴーストデータや状態変更はありませんでした。")

    # =========================================================================
    # 重複検出（知覚ハッシュ・メタデータキャッシュ）関連メソッド
    # =========================================================================

    @staticmethod
    def extract_folder_name(file_path: str) -> str:
        """
        file_path（例: 'data/images/202501/img.jpg'）から data/images 配下のフォルダ名を抽出する。
        data/images 直下の場合は '.' を返す。
        """
        norm = file_path.replace("\\", "/")
        prefix = "data/images/"
        if norm.startswith(prefix):
            rel = norm[len(prefix):]
        else:
            rel = norm
        parent = Path(rel).parent.as_posix()
        return parent if parent else "."

    def get_image_folders(self) -> list[str]:
        """
        未削除画像が存在するフォルダ名の一覧をソート済みで返す。
        """
        cursor = self.conn.cursor()
        cursor.execute("SELECT file_path FROM images WHERE is_deleted = 0")
        folders = set()
        for row in cursor.fetchall():
            folders.add(self.extract_folder_name(row["file_path"]))
        # ルート('.')があれば先頭に、それ以外は降順（年月フォルダが新しい順に見やすい）
        has_root = "." in folders
        folders.discard(".")
        sorted_folders = sorted(folders, reverse=True)
        if has_root:
            sorted_folders.insert(0, ".")
        return sorted_folders

    def get_images_for_hashing(self, folder: str | None = None, force: bool = False) -> list[dict]:
        """
        ハッシュ計算対象（未削除、かつ force=False なら未キャッシュのみ）の画像リストを返す。
        """
        cursor = self.conn.cursor()
        if force:
            cursor.execute("SELECT id, file_path FROM images WHERE is_deleted = 0 ORDER BY id")
        else:
            cursor.execute("SELECT id, file_path FROM images WHERE is_deleted = 0 AND is_hashed = 0 ORDER BY id")
        rows = cursor.fetchall()
        results = []
        for row in rows:
            if folder and self.extract_folder_name(row["file_path"]) != folder:
                continue
            results.append({"id": row["id"], "file_path": row["file_path"]})
        return results

    def update_image_hashes_batch(self, records: list[tuple]):
        """
        複数画像のハッシュ・解像度・ファイルサイズを一括更新する。
        records: [(phash, width, height, file_size, image_id), ...]
        """
        if not records:
            return
        cursor = self.conn.cursor()
        cursor.executemany(
            '''
            UPDATE images
            SET phash = ?, width = ?, height = ?, file_size = ?, is_hashed = 1
            WHERE id = ?
            ''',
            records,
        )
        self.conn.commit()

    def get_hash_stats(self, folder: str | None = None) -> dict:
        """
        キャッシュ済み件数と総件数（未削除画像）を返す。
        """
        cursor = self.conn.cursor()
        if not folder:
            cursor.execute(
                '''
                SELECT
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN is_hashed = 1 AND phash IS NOT NULL THEN 1 ELSE 0 END) AS cached_count
                FROM images
                WHERE is_deleted = 0
                '''
            )
            row = cursor.fetchone()
            return {
                "total_count": row["total_count"] or 0,
                "cached_count": row["cached_count"] or 0,
            }

        cursor.execute("SELECT file_path, is_hashed, phash FROM images WHERE is_deleted = 0")
        total_count = 0
        cached_count = 0
        for row in cursor.fetchall():
            if self.extract_folder_name(row["file_path"]) != folder:
                continue
            total_count += 1
            if row["is_hashed"] == 1 and row["phash"] is not None:
                cached_count += 1
        return {
            "total_count": total_count,
            "cached_count": cached_count,
        }

    def _row_to_duplicate_image_dict(self, row) -> dict:
        folder_name = self.extract_folder_name(row["file_path"])
        tags_str = row["tags_combined"] or ""
        tags_list = [t for t in tags_str.split() if t]
        return {
            "id": row["id"],
            "file_path": row["file_path"],
            "folder": folder_name,
            "filename": Path(row["file_path"]).name,
            "ext": Path(row["file_path"]).suffix.lstrip(".").upper(),
            "file_mtime": row["file_mtime"],
            "phash": row["phash"],
            "width": row["width"] or 0,
            "height": row["height"] or 0,
            "file_size": row["file_size"] or 0,
            "is_favorite": int(row["is_favorite"] or 0),
            "tag_count": len(tags_list),
            "tags": tags_list,
        }

    def get_hashed_images(self, folder: str | None = None) -> list[dict]:
        """
        重複比較用にハッシュ計算済み（未削除・有効pHashあり）の画像レコード一覧を返す。
        """
        cursor = self.conn.cursor()
        cursor.execute(
            '''
            SELECT id, file_path, file_mtime, phash, width, height, file_size, is_favorite, tags_combined
            FROM images
            WHERE is_deleted = 0
              AND is_hashed = 1
              AND phash IS NOT NULL
              AND width > 0
              AND height > 0
            ORDER BY id
            '''
        )
        results = []
        for row in cursor.fetchall():
            if folder and self.extract_folder_name(row["file_path"]) != folder:
                continue
            results.append(self._row_to_duplicate_image_dict(row))
        return results

    def get_duplicate_images_by_ids(self, image_ids: list[int]) -> dict[int, dict]:
        """
        指定されたID群のうち未削除（is_deleted = 0）の画像メタデータだけを高速に取得して辞書で返す。
        """
        unique_ids = list({int(i) for i in image_ids})
        if not unique_ids:
            return {}
        cursor = self.conn.cursor()
        img_map: dict[int, dict] = {}
        chunk_size = 900
        for i in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[i : i + chunk_size]
            placeholders = ",".join(["?"] * len(chunk))
            cursor.execute(
                f'''
                SELECT id, file_path, file_mtime, phash, width, height, file_size, is_favorite, tags_combined
                FROM images
                WHERE is_deleted = 0
                  AND id IN ({placeholders})
                ''',
                chunk,
            )
            for row in cursor.fetchall():
                item = self._row_to_duplicate_image_dict(row)
                img_map[item["id"]] = item
        return img_map

    def resolve_duplicate_image(
        self,
        trash_id: int,
        keep_ids: list[int],
        merge_metadata: bool = True,
    ) -> dict:
        """
        重複画像の1枚をゴミ箱（data/trash/）へ論理削除する。
        merge_metadata=True の場合、削除側がお気に入り(is_favorite=1)であれば
        残す側（keep_ids）へお気に入り状態を引き継いでからゴミ箱へ移動する。
        """
        cursor = self.conn.cursor()
        cursor.execute(
            "SELECT id, file_path, is_deleted, is_favorite, view_count, last_viewed_at FROM images WHERE id = ?",
            (trash_id,),
        )
        target_row = cursor.fetchone()
        if not target_row:
            return {"trashed": False, "trashed_id": None, "inherited_favorite": False, "error": "対象の画像が見つかりません"}
        if target_row["is_deleted"] == 1:
            return {"trashed": False, "trashed_id": None, "inherited_favorite": False, "error": "すでにゴミ箱へ移動済みです"}

        valid_keep_ids = [kid for kid in keep_ids if kid != trash_id]
        if valid_keep_ids:
            placeholders = ",".join(["?"] * len(valid_keep_ids))
            cursor.execute(
                f"SELECT id FROM images WHERE id IN ({placeholders}) AND is_deleted = 0",
                valid_keep_ids,
            )
            valid_keep_ids = [r["id"] for r in cursor.fetchall()]

        inherited_favorite = False
        was_favorite = target_row["is_favorite"] == 1

        if was_favorite:
            if not merge_metadata or not valid_keep_ids:
                return {
                    "trashed": False,
                    "trashed_id": None,
                    "inherited_favorite": False,
                    "error": "お気に入り画像は引き継ぎ先なしでゴミ箱へ移動できません",
                }
            # 残す側へお気に入りを引き継ぎ、削除側の保護フラグを解除してから論理削除する
            placeholders = ",".join(["?"] * len(valid_keep_ids))
            cursor.execute(
                f"UPDATE images SET is_favorite = 1 WHERE id IN ({placeholders})",
                valid_keep_ids,
            )
            cursor.execute("UPDATE images SET is_favorite = 0 WHERE id = ?", (trash_id,))
            self.conn.commit()
            inherited_favorite = True

        trashed_ids = self.trash_images([trash_id])
        if not trashed_ids:
            # 移動に失敗した場合はお気に入りフラグを元に戻す
            if was_favorite:
                cursor.execute("UPDATE images SET is_favorite = 1 WHERE id = ?", (trash_id,))
                self.conn.commit()
            return {
                "trashed": False,
                "trashed_id": None,
                "inherited_favorite": False,
                "error": "ファイル移動に失敗しました（ファイルが存在しないかロックされている可能性があります）",
            }

        # 重複解消で残す画像へ閲覧回数・最終閲覧日時も引き継ぐ
        trash_view_count = int(target_row["view_count"] or 0)
        trash_last_viewed_at = target_row["last_viewed_at"]
        if merge_metadata and valid_keep_ids and (trash_view_count > 0 or trash_last_viewed_at is not None):
            placeholders = ",".join(["?"] * len(valid_keep_ids))
            cursor.execute(
                f'''
                UPDATE images
                SET view_count = COALESCE(view_count, 0) + ?,
                    last_viewed_at = CASE
                        WHEN ? IS NULL THEN last_viewed_at
                        WHEN last_viewed_at IS NULL THEN ?
                        ELSE MAX(last_viewed_at, ?)
                    END
                WHERE id IN ({placeholders})
                ''',
                [trash_view_count, trash_last_viewed_at, trash_last_viewed_at, trash_last_viewed_at, *valid_keep_ids],
            )
            self.conn.commit()

        return {
            "trashed": True,
            "trashed_id": trash_id,
            "inherited_favorite": inherited_favorite,
        }

    def add_ignored_duplicate_pairs(self, image_ids: list[int]) -> int:
        """
        指定された画像ID群のすべての組み合わせを「重複ではない（除外）」ペアとして登録する。
        """
        unique_ids = sorted(set(int(i) for i in image_ids))
        if len(unique_ids) < 2:
            return 0
        pairs = []
        for idx in range(len(unique_ids)):
            for jdx in range(idx + 1, len(unique_ids)):
                pairs.append((unique_ids[idx], unique_ids[jdx]))
        cursor = self.conn.cursor()
        cursor.executemany(
            "INSERT OR IGNORE INTO duplicate_ignored_pairs (image_id_a, image_id_b) VALUES (?, ?)",
            pairs,
        )
        self.conn.commit()
        return len(pairs)

    def get_ignored_duplicate_pairs(self) -> set[tuple[int, int]]:
        """
        除外登録されている画像IDペア (a < b) の集合を返す。
        """
        cursor = self.conn.cursor()
        cursor.execute("SELECT image_id_a, image_id_b FROM duplicate_ignored_pairs")
        return {(int(row["image_id_a"]), int(row["image_id_b"])) for row in cursor.fetchall()}

# --- ここから単体テスト用コード ---
if __name__ == "__main__":
    import sys

    print("=== データベースの論理削除・復元テスト ===")
    db = ImageDatabase(db_path="data/db/index.db")

    cursor = db.conn.cursor()
    cursor.execute("PRAGMA table_info(images)")
    cols = [r["name"] for r in cursor.fetchall()]
    print(f"1. imagesテーブルのカラム確認: {'is_deleted' in cols} (columns: {cols})")

    # コマンドライン引数:
    #   python -m core.database empty_trash   -> ゴミ箱(is_deleted=1)の画像を全て完全削除
    #   python -m core.database trash <id>    -> 指定IDを論理削除（data/trash へ移動）
    #   python -m core.database restore <id>  -> 指定IDを復元（data/images へ戻す）
    #   引数なし                              -> 先頭1件を使って自動で「論理削除 -> 復元」の往復テストを実行
    if len(sys.argv) >= 2 and sys.argv[1] == "empty_trash":
        db.empty_trash()
    elif len(sys.argv) >= 3 and sys.argv[1] in ("trash", "restore"):
        action = sys.argv[1]
        target_id = int(sys.argv[2])
        if action == "trash":
            res = db.trash_images([target_id])
            row = db.get_image_by_id(target_id)
            trash_p = db.get_trash_path(row["file_path"]) if row else ""
            print(f"[trash完了] ID={res}, is_deleted={row['is_deleted'] if row else None}")
            print(f"  元パス実在: {os.path.exists(row['file_path'])}, trashパス実在({trash_p}): {os.path.exists(trash_p)}")
        else:
            res = db.restore_images([target_id])
            row = db.get_image_by_id(target_id)
            trash_p = db.get_trash_path(row["file_path"]) if row else ""
            print(f"[restore完了] ID={res}, is_deleted={row['is_deleted'] if row else None}")
            print(f"  元パス実在({row['file_path']}): {os.path.exists(row['file_path'])}, trashパス実在: {os.path.exists(trash_p)}")
    else:
        cursor.execute("SELECT id, file_path FROM images WHERE is_deleted = 0 LIMIT 1")
        sample = cursor.fetchone()
        if sample:
            test_id = sample["id"]
            orig_path = sample["file_path"]
            trash_path = db.get_trash_path(orig_path)
            print(f"\n2. サンプル画像 (ID={test_id}) で往復テストを実行します")
            print(f"   元パス  : {orig_path}")
            print(f"   Trash先 : {trash_path}")

            # 論理削除
            db.trash_images([test_id])
            after_trash = db.get_image_by_id(test_id)
            print(f"\n[Step A: trash_images 実行後]")
            print(f"   DB is_deleted       : {after_trash['is_deleted']}")
            print(f"   data/images に存在? : {os.path.exists(orig_path)}")
            print(f"   data/trash  に存在? : {os.path.exists(trash_path)}")
            print(f"   サムネイル温存?     : {os.path.exists(after_trash['thumbnail_path'])}")

            # 復元
            db.restore_images([test_id])
            after_restore = db.get_image_by_id(test_id)
            print(f"\n[Step B: restore_images 実行後]")
            print(f"   DB is_deleted       : {after_restore['is_deleted']}")
            print(f"   data/images に存在? : {os.path.exists(orig_path)}")
            print(f"   data/trash  に存在? : {os.path.exists(trash_path)}")
            print(f"   タグ情報の温存確認  : {bool(after_restore['tags_combined'])}")
        else:
            print("テスト対象の画像がDBに登録されていません。")

    db.close()
    print("\n=== テストが正常に完了しました ===")
