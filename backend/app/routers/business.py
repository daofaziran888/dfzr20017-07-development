"""跨模块业务接口：提供模块间关联查询和工作流数据。"""
from __future__ import annotations

from fastapi import APIRouter

from app.business import (
    aggregate_annual_data,
    calculate_funding_priority,
    class_capacity_detail,
    count_master_trainings,
    evaluate_voucher_admission,
    find_class,
    get_endangerment_level,
    get_inheritor_names,
    get_heritage_item_names,
    get_restoration_recommendations,
    get_training_quota,
    get_workshop_names,
    get_document_titles,
    store,
)

router = APIRouter(prefix="/api/business", tags=["跨模块业务"])


@router.get("/heritage-items")
def list_heritage_items() -> list[str]:
    """已确认的非遗项目名称列表，供传承人、技艺实录等模块引用。"""
    return get_heritage_item_names()


@router.get("/inheritors")
def list_inheritors() -> list[str]:
    """已确认的传承人姓名列表，供授徒、展演等模块引用。"""
    return get_inheritor_names()


@router.get("/workshops")
def list_workshops() -> list[str]:
    """已确认传习所名称列表。"""
    return get_workshop_names()


@router.get("/document-titles")
def list_document_titles() -> list[str]:
    """已确认文献档案标题列表。"""
    return get_document_titles()


@router.get("/funding-priority")
def funding_priority(project: str) -> dict:
    """根据项目名称查询拨款优先级和建议金额。"""
    return calculate_funding_priority(project)


@router.get("/endanger-level")
def endanger_level(project: str) -> dict:
    """查询项目的濒危等级。"""
    level = get_endangerment_level(project)
    return {"project": project, "endanger_level": level or "未评估"}


@router.get("/training-quota")
def training_quota(master: str) -> dict:
    """查询传承人的授徒名额上限和已用名额。"""
    quota = get_training_quota(master)
    used = count_master_trainings(master)
    return {"master": master, "quota": quota, "used": used, "remaining": max(0, quota - used)}


@router.get("/restoration-recommendations")
def restoration_recommendations() -> list[dict]:
    """从田野调查中提取的修复建议列表。"""
    return get_restoration_recommendations()


@router.get("/aggregate/{year}")
def aggregate_report(year: str) -> dict:
    """聚合所有模块数据，用于生成年度报告。"""
    return aggregate_annual_data(year)


@router.get("/workshop-classes")
def workshop_classes(venue: str | None = None, period: str | None = None) -> list[dict]:
    """按场所和开课周期查询班次及其本期容量核算。"""
    result = []
    for row in store.rows("workshop_class"):
        if row.get("status") == "已撤回":
            continue
        if venue is not None and row.get("场所名称") != venue:
            continue
        if period is not None and row.get("开课周期") != period:
            continue
        result.append(class_capacity_detail(row))
    return result


@router.get("/class-capacity")
def class_capacity(class_name: str, venue: str) -> dict:
    """查询单个班次本期人数上限与席位占用（按场所和开课周期生效）。"""
    class_row = find_class(class_name, venue)
    if class_row is None:
        return {"ok": False, "message": f"班次「{class_name}」在场所「{venue}」不存在或已撤回"}
    return {"ok": True, **class_capacity_detail(class_row)}


@router.get("/voucher-admission/{voucher_id}")
def voucher_admission(voucher_id: int) -> dict:
    """查询换班请求的准入结果：返回办理时固化的历史快照，并按当前容量重新核算。

    目标班容量修改生效后，历史准入结果仍可从快照查询；重算结果仅供参考，
    不覆盖已经固化的办理结论。
    """
    voucher = next((r for r in store.rows("class_voucher")
                    if r.get("id") == voucher_id), None)
    if voucher is None:
        return {"ok": False, "message": f"换班名额凭单 {voucher_id} 不存在或已归档"}
    admitted, reason, snapshot = evaluate_voucher_admission(
        voucher.get("学员姓名", ""), voucher.get("场所名称", ""),
        voucher.get("原班次", ""), voucher.get("目标班次", ""),
        voucher.get("开课周期", ""), exclude_id=voucher_id,
    )
    return {
        "ok": True,
        "凭单编号": voucher.get("凭单编号"),
        "凭单状态": voucher.get("status"),
        "历史准入结果": voucher.get("准入结果", ""),
        "历史准入说明": voucher.get("准入说明", ""),
        "办理时容量快照": voucher.get("准入快照", {}),
        "评定履历": voucher.get("评定履历", []),
        "当前重算准入": "准入" if admitted else "不准入",
        "当前重算说明": reason,
        "当前容量快照": snapshot,
    }