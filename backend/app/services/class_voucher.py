"""换班名额凭单领域服务：随班次生效的调班席位凭证。

办理流程：
1. 登记申请：校验学员当前实际在读、原/目标班次同场所同周期，预占目标班一席；
2. 办理换班：按申请时与办理时的有效容量固化准入结果（快照可追溯，容量
   后续修改不影响历史结果查询）；准入则在同一事务内迁移在读归班；
3. 撤回/不准入：不释放原班席位给第三人，待决预占随状态结束而解除。
"""
from __future__ import annotations

from typing import Any

from app.business import (
    VOUCHER_ADMITTED,
    VOUCHER_DONE,
    VOUCHER_PENDING,
    VOUCHER_WITHDRAWN,
    active_enrollments,
    apply_voucher,
    evaluate_voucher_admission,
    find_class,
    find_workshop,
    next_record_number,
    now_text,
    pending_vouchers,
)
from app.services.base import BaseModuleService
from app.store import store


class ClassVoucherService(BaseModuleService):
    MODULE = "class_voucher"
    ENTITY = "换班名额凭单"
    OPERATION_TERM = "办理换班"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "凭单编号", "学员姓名", "场所名称", "原班次", "目标班次", "开课周期",
        "准入结果", "准入说明", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["学员姓名", "场所名称", "原班次", "目标班次", "开课周期"]
    STATUS_ORDER = ["草稿", "待决", "准入", "不准入", "已换班", "已撤回"]
    ACTION_RULES = {
        "提交申请": "待决",
        "办理换班": "已换班",
        "撤回申请": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回申请"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        student = str(values.get("学员姓名", "")).strip()
        venue = str(values.get("场所名称", "")).strip()
        origin = str(values.get("原班次", "")).strip()
        target = str(values.get("目标班次", "")).strip()
        period = str(values.get("开课周期", "")).strip()

        if pending_vouchers(student=student):
            return None, [f"学员「{student}」已有待决换班申请，须先返回结果后再提交新申请"]
        if find_workshop(venue) is None:
            return None, [f"场所「{venue}」未在已确认传习所中找到，不能办理换班"]
        origin_class = find_class(origin, venue)
        target_class = find_class(target, venue)
        if origin_class is None:
            return None, [f"原班次「{origin}」在场所「{venue}」不存在或已撤回"]
        if target_class is None:
            return None, [f"目标班次「{target}」在场所「{venue}」不存在或已撤回"]
        if target_class.get("status") == "已结束":
            return None, [f"目标班次「{target}」已结束，本期空位不能支撑调入"]
        if origin_class.get("status") == "已结束":
            return None, [f"原班次「{origin}」已结束，不能作为调出班次"]
        if origin == target:
            return None, ["原班次与目标班次相同，无需换班"]
        if origin_class.get("开课周期") != period or target_class.get("开课周期") != period:
            return None, [f"原班次与目标班次须与本期「{period}」开课周期一致"]
        current = active_enrollments(student=student)
        if not current:
            return None, [f"学员「{student}」当前无在读归班，仅实际在读学员可办理换班"]
        if current[0].get("班次名称") != origin:
            return None, [(f"学员「{student}」实际在读于「{current[0].get('班次名称')}」，"
                           f"与申请原班次「{origin}」不符")]
        admitted, reason, snapshot = evaluate_voucher_admission(
            student, venue, origin, target, period
        )
        if not admitted:
            # 无空位时直接拒绝受理，待决队列本身受有效容量约束，
            # 不允许不准入的申请进入待决而继续预占席位造成超发
            return None, [reason]
        number, code = next_record_number(self.MODULE, "VCHR")
        values["凭单编号"] = code
        values["准入结果"] = VOUCHER_ADMITTED
        values["准入说明"] = reason
        values.setdefault("登记编号", code)
        values["备注说明"] = (str(values.get("备注说明") or "")
                              + "[提交后进入待决，目标班席位预占至申请返回]").strip()
        entry, create_missing = super()._create_entry(values)
        if entry is not None:
            # 快照与履历不进列表字段，直接挂在记录上供办理与追溯使用
            entry["准入快照"] = snapshot
            entry["评定履历"] = [{
                "评定时间": now_text(),
                "准入结果": VOUCHER_ADMITTED,
                "准入说明": reason,
                "容量快照": snapshot,
            }]
            entry["status"] = VOUCHER_PENDING
            entry["pending"] = True
        return entry, create_missing

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "办理换班":
            # 换班生效同时改写凭单与归班，登记在同一写事务内，避免席位超发
            with store.edit(self.MODULE, "enrollment"):
                return apply_voucher(entry_id)
        return super().run_action(entry_id, action, remark=remark)

    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "提交申请":
            if entry.get("status") == VOUCHER_DONE:
                return None, "该凭单已换班生效，不能重复提交"
            entry["status"] = VOUCHER_PENDING
            entry["pending"] = True
            return entry, "换班申请已提交，目标班席位预占至申请返回"
        if action == "撤回申请":
            if entry.get("status") == VOUCHER_DONE:
                return None, "该凭单已换班生效，不能撤回"
            entry["status"] = VOUCHER_WITHDRAWN
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, "换班申请已撤回，预占席位释放，原班归班保持不变"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry["status"] = target
        entry["pending"] = target == VOUCHER_PENDING
        return entry, f"{self.ENTITY}已{action}"
