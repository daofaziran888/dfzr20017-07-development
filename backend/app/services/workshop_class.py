"""传习班次领域服务：班次容量按传习场所与开课周期生效。

本期人数上限取「场所学员容量」与「班次容量」的较小值；已结束的班次和
其他场所的空位都不能支撑本期调入。容量调整通过动作携带新容量办理，
缩减不得低于当前硬占用（在读归班 + 已生效换班）。
"""
from __future__ import annotations

from typing import Any

from app.business import (
    CLASS_ENDED,
    change_class_capacity,
    class_effective_capacity,
    find_workshop,
    workshop_capacity,
    _to_int,
)
from app.services.base import BaseModuleService
from app.store import store


class WorkshopClassService(BaseModuleService):
    MODULE = "workshop_class"
    ENTITY = "传习班次"
    OPERATION_TERM = "开班"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "场所名称", "班次名称", "开课周期", "班次容量", "有效容量", "容量变更",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["场所名称", "班次名称", "开课周期", "班次容量"]
    STATUS_ORDER = ["草稿", "待确认", "开班中", "已结束", "已撤回"]
    ACTION_RULES = {
        "开班": "开班中",
        "提交确认": "待确认",
        "调整容量": "开班中",
        "结束班次": "已结束",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录", "结束班次"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        capacity = _to_int(values.get("班次容量"), default=-1)
        if capacity < 0:
            values["备注说明"] = (str(values.get("备注说明") or "")
                                  + "[提醒：班次容量须为非负整数，已按 0 暂存]").strip()
            values["班次容量"] = 0
        venue = values.get("场所名称", "")
        site_cap = workshop_capacity(venue)
        if site_cap is None:
            values["备注说明"] = (str(values.get("备注说明") or "")
                                  + f"[提醒：场所「{venue}」尚未确认登记，开班前请先在传习所模块确认]").strip()
            values["有效容量"] = capacity
        else:
            values["有效容量"] = min(site_cap, capacity)
        return super()._create_entry(values)

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "调整容量":
            with store.edit(self.MODULE):
                entry = store.find(self.MODULE, entry_id)
                if entry is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                if not str(remark or "").strip():
                    return None, "调整容量须在备注中携带新的班次容量（非负整数）"
                updated, message = change_class_capacity(entry, remark)
                if updated is None:
                    return None, message
                return updated, message
        return super().run_action(entry_id, action, remark=remark)

    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "开班":
            workshop = find_workshop(entry.get("场所名称", ""))
            if workshop is None:
                return None, (f"场所「{entry.get('场所名称', '')}」未在已确认传习所中找到，"
                              "请先确认场所后再开班")
            entry["有效容量"] = class_effective_capacity(entry)
            entry["pending"] = False
            entry["status"] = "开班中"
            return entry, (f"传习班次已开班，本期「{entry.get('开课周期', '')}」"
                           f"有效容量{entry['有效容量']}席")
        if action == "结束班次":
            entry["status"] = CLASS_ENDED
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "班次已结束，本期空位不再支撑调入"
        if action == "撤回记录":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "传习班次已撤回"
        # 提交确认等通用动作
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry["status"] = target
        entry["pending"] = target not in ("开班中", "已结束", "已撤回")
        return entry, f"{self.ENTITY}已{action}"
