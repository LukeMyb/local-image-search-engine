export interface FavoriteRollbackInfo {
  /** 削除前にお気に入りだった画像ID（復元時にお気に入りへ戻す） */
  restoreFavoriteIds: number[];
  /** 引き継ぎ先のうち、引き継ぎ前はお気に入りでなかった画像ID（Undo時にお気に入り解除する） */
  unfavoriteIds: number[];
}

export interface TrashHistoryEntry {
  ids: number[];
  label: string;
  source: "viewer" | "selection" | "duplicate";
  timestamp: number;
  favoriteRollback?: FavoriteRollbackInfo;
}

export const MAX_TRASH_HISTORY = 10;
const STORAGE_KEY = "trashUndoHistory";

export function loadTrashHistory(): TrashHistoryEntry[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.slice(-MAX_TRASH_HISTORY);
  } catch {
    return [];
  }
}

export function saveTrashHistory(entries: TrashHistoryEntry[]): void {
  if (typeof window === "undefined") return;
  try {
    sessionStorage.setItem(
      STORAGE_KEY,
      JSON.stringify(entries.slice(-MAX_TRASH_HISTORY))
    );
  } catch {
    // sessionStorage容量超過等は無視
  }
}
