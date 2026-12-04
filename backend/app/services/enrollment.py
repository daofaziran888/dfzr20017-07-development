"""在读归班领域服务：登记学员当前实际在读的班次席位。

只有实际在读学员才能办理换班；同一学员在任何时刻只允许存在一份在读归班，
重复办理不会新建第二份。归班容量受班次有效容量与待决换班预占共同约束。
"""
from __future__ import annotations

from typing import Any

from app.business import (
    CLASS_ENDED,
    ENROLLMENT_ACTIVE,
    active_enrollments,
    class_capacity_detail,
    find_class,
    find_workshop,
)
from app.services.base import BaseModuleService
from app.store import store


class EnrollmentService(BaseModuleService):
    MODULE = "enrollment"
    ENTITY = "在读归班"
    OPERATION_TERM = "确认归班"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "学员姓名", "场所名称", "班次名称", "开课周期", "归班编号", "关联凭单",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["学员姓名", "场所名称", "班次名称", "开课周期"]
    STATUS_ORDER = ["草稿", "待确认", "在读", "已离班", "已撤回"]
    ACTION_RULES = {
        "确认归班": "在读",
        "提交确认": "待确认",
        "登记离班": "已离班",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录", "登记离班"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        student = str(values.get("学员姓名", "")).strip()
        venue = str(values.get("场所名称", "")).strip()
        class_name = str(values.get("班次名称", "")).strip()
        period = str(values.get("开课周期", "")).strip()

        if active_enrollments(student=student):
            return None, [f"学员「{student}」已存在在读归班，重复办理不会新建第二份在读记录"]
        workshop = find_workshop(venue)
        if workshop is None:
            return None, [f"场所「{venue}」未在已确认传习所中找到，无法办理归班"]
        class_row = find_class(class_name, venue)
        if class_row is None:
            return None, [f"班次「{class_name}」在场所「{venue}」不存在或已撤回"]
        if class_row.get("status") == CLASS_ENDED:
            return None, [f"班次「{class_name}」已结束，本期不再接收归班"]
        if class_row.get("开课周期") != period:
            return None, [(f"班次「{class_name}」开课周期为「{class_row.get('开课周期')}」，"
                           f"与登记周期「{period}」不一致")]
        detail = class_capacity_detail(class_row)
        if detail["剩余名额"] <= 0:
            return None, [(f"班次「{class_name}」本期有效容量{detail['有效容量']}席已满"
                           f"（在读{detail['硬占用']}人、待决预占{detail['待决预占']}席）")]
        values["开课周期"] = class_row.get("开课周期", period)
        return super()._create_entry(values)

    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "确认归班":
            student = entry.get("学员姓名", "")
            other = next((r for r in active_enrollments(student=student)
                          if r.get("id") != entry_id), None)
            if other is not None:
                return None, (f"学员「{student}」已在班次「{other.get('班次名称')}」在读，"
                              "不能再建立第二份在读归班")
            class_row = find_class(entry.get("班次名称", ""), entry.get("场所名称", ""))
            if class_row is not None and class_row.get("status") == CLASS_ENDED:
                return None, f"班次「{entry.get('班次名称', '')}」已结束，不能确认归班"
            entry["status"] = ENROLLMENT_ACTIVE
            entry["pending"] = False
            return entry, "在读归班已确认"
        if action == "登记离班":
            entry["status"] = "已离班"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "已登记离班，原班席位按实际结果释放"
        if action == "撤回记录":
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "在读归班已撤回"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry["status"] = target
        entry["pending"] = target not in ("在读", "已离班", "已撤回")
        return entry, f"{self.ENTITY}已{action}"
