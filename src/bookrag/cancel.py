"""用戶主動取消 —— 一個**唔係錯誤**嘅例外。

⚠️ 點解要特登開一個模組？
   取消同「真失敗」係兩件完全唔同嘅事：
     - 真失敗 → UI 應該出紅色錯誤 + 解決方法
     - 取消   → UI 應該出中性嘅「已取消」，唔應該嚇用戶
   如果共用 `ParseError` / `ValueError`，`friendly_error()` 就會把取消
   當成錯誤，彈出「處理失敗：…」——咁就係講錯嘢。

⚠️ 取消係**協作式**（cooperative）：長時間嘅迴圈（解析每一批頁、
   嵌入每一節）要自己主動叫 `should_cancel()` 檢查。冇得由外面硬殺
   thread（Python 冇安全嘅 thread kill），所以檢查點要**夠密**，
   否則用戶撳完取消都要等好耐。

標準用法：

    from ..cancel import Cancelled, CancelFn

    def long_task(should_cancel: CancelFn | None = None) -> None:
        for i, item in enumerate(items):
            if should_cancel and should_cancel():
                raise Cancelled()
            do_work(item)
"""
from __future__ import annotations

from typing import Callable

# 檢查函式：回傳 True = 用戶已經要求取消
CancelFn = Callable[[], bool]


class Cancelled(Exception):
    """用戶中途取消。

    ⚠️ 呢個係**正常控制流程**，唔係錯誤。呼叫者應該：
       1. 收拾好半途寫入嘅資料（rollback）
       2. 原樣 `raise` 上去（唔好包成 ParseError / ValueError）
    """