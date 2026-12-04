"""跨模块业务规则引擎：所有模块间的联动校验、工作流约束和聚合逻辑。"""
from __future__ import annotations

from typing import Any

from app.store import store

# ---- 濒危等级映射 ----
ENDANGER_LEVELS = ["安全", "关注", "濒危", "严重濒危", "已消失"]
ENDANGER_FUNDING_MULTIPLIER = {
    "安全": 1.0,
    "关注": 1.5,
    "濒危": 3.0,
    "严重濒危": 5.0,
    "已消失": 10.0,
}
BASE_FUNDING = 100000  # 基础拨款额度（元）

# ---- 传承人级别 ----
INHERITOR_LEVELS = ["县级", "市级", "省级", "国家级", "世界级"]
LEVEL_TRAINING_QUOTA = {
    "县级": 2,
    "市级": 5,
    "省级": 10,
    "国家级": 15,
    "世界级": 20,
}


def get_heritage_item_names() -> list[str]:
    """获取所有已确认的非遗项目名称列表，供前端下拉框参考。"""
    rows = store.rows("heritage_item")
    return list({r.get("项目名称", "") for r in rows if r.get("status") == "已确认" and r.get("项目名称")})


def get_confirmed_inheritors() -> list[dict[str, Any]]:
    """获取所有已确认传承人。"""
    return [r for r in store.rows("inheritor") if r.get("status") == "已确认"]


def get_inheritor_names() -> list[str]:
    """获取已确认传承人姓名列表。"""
    return [r.get("姓名", "") for r in get_confirmed_inheritors() if r.get("姓名")]


def get_workshop_names() -> list[str]:
    """获取已确认传习所名称列表。"""
    return [r.get("场所名称", "") for r in store.rows("workshop")
            if r.get("status") == "已确认" and r.get("场所名称")]


def get_document_titles() -> list[str]:
    """获取已确认文献标题列表。"""
    return [r.get("文献标题", "") for r in store.rows("documentation")
            if r.get("status") == "已确认" and r.get("文献标题")]


# ---- 跨模块校验规则 ----

def validate_heritage_item_for_inheritor(project_name: str) -> str | None:
    """传承人认定时：必须关联到已确认的非遗项目。"""
    items = get_heritage_item_names()
    if project_name not in items:
        return f"「{project_name}」未在已确认的非遗项目中找到，请先在非遗项目模块录入并确认该项目"
    return None


def validate_inheritor_for_skill_record(inheritor_name: str) -> str | None:
    """技艺实录时：记录人必须是已确认的传承人。"""
    names = get_inheritor_names()
    if inheritor_name not in names:
        return f"「{inheritor_name}」未在传承人名录中找到，请先在传承人名录模块认定该传承人"
    return None


def validate_inheritor_for_training(master_name: str) -> str | None:
    """授徒登记时：师傅必须是已确认的传承人。"""
    inheritors = get_confirmed_inheritors()
    master = next((r for r in inheritors if r.get("姓名") == master_name), None)
    if not master:
        return f"「{master_name}」未在传承人名录中找到，请先在传承人名录模块认定该传承人"
    return None


def get_training_quota(master_name: str) -> int:
    """根据传承人级别获取授徒名额上限。"""
    inheritors = get_confirmed_inheritors()
    master = next((r for r in inheritors if r.get("姓名") == master_name), None)
    if not master:
        return 0
    level = master.get("认定级别", "县级")
    return LEVEL_TRAINING_QUOTA.get(level, 2)


def count_master_trainings(master_name: str) -> int:
    """统计某传承人当前的授徒记录数。"""
    return sum(1 for r in store.rows("training")
               if r.get("师傅姓名") == master_name and r.get("status") != "已撤回")


def validate_training_quota(master_name: str) -> str | None:
    """检查授徒名额是否已满。"""
    quota = get_training_quota(master_name)
    current = count_master_trainings(master_name)
    if current >= quota:
        return f"「{master_name}」当前授徒名额已满（上限{quota}人），无法继续登记"
    return None


def validate_workshop_for_training(workshop_name: str) -> str | None:
    """授徒登记时：可关联到传习所。"""
    names = get_workshop_names()
    if workshop_name and workshop_name not in names:
        return f"「{workshop_name}」未在已确认传习所中找到"
    return None


def validate_survey_for_endangerment(survey_object: str) -> str | None:
    """濒危评估时：评估对象应在田野调查中有记录。"""
    survey_objects = [r.get("调查对象", "") for r in store.rows("survey")
                      if r.get("status") == "已确认" and r.get("调查对象")]
    if survey_object not in survey_objects:
        return f"「{survey_object}」未在已确认的田野调查中找到，建议先进行田野调查"
    return None


def get_endangerment_level(project_name: str) -> str | None:
    """获取项目的濒危等级。"""
    assessments = [r for r in store.rows("endangerment")
                   if r.get("评估项目") == project_name and r.get("status") == "已确认"]
    if not assessments:
        return None
    levels = [a.get("濒危等级", "") for a in assessments]
    # 返回最高等级
    for level in reversed(ENDANGER_LEVELS):
        if level in levels:
            return level
    return levels[0] if levels else None


def calculate_funding_priority(project_name: str) -> dict[str, Any]:
    """根据濒危等级计算拨款优先级和推荐金额。"""
    level = get_endangerment_level(project_name)
    multiplier = ENDANGER_FUNDING_MULTIPLIER.get(level, 1.0) if level else 1.0
    recommended = BASE_FUNDING * multiplier
    return {
        "project": project_name,
        "endanger_level": level or "未评估",
        "priority": "高" if multiplier >= 3.0 else "中" if multiplier >= 1.5 else "低",
        "recommended_funding": recommended,
        "multiplier": multiplier,
    }


def validate_documentation_for_digital_archive(source_file: str) -> str | None:
    """数字档案提交时：源文件应对应已确认的文献档案。"""
    docs = get_document_titles()
    if source_file and source_file not in docs:
        return f"「{source_file}」未在已确认文献档案中找到，请先在文献档案模块编目入库"
    return None


def validate_documentation_for_restoration(restore_target: str) -> str | None:
    """修复保护时：修复对象应对应已确认的文献条目。"""
    docs = get_document_titles()
    if restore_target and restore_target not in docs:
        return f"「{restore_target}」未在已确认文献档案中找到"
    return None


def get_products_for_cooperation(product_name: str) -> list[dict[str, Any]]:
    """合作交流时：确认关联的文创产品。"""
    return [r for r in store.rows("product_dev")
            if r.get("产品名称") == product_name and r.get("status") == "已确认"]


def get_cooperations_for_rights(cooperation_partner: str) -> list[dict[str, Any]]:
    """知识产权登记时：确认关联的合作协议。"""
    return [r for r in store.rows("cooperation")
            if r.get("合作方") == cooperation_partner and r.get("status") == "已确认"]


# ---- 年度报告聚合 ----

def aggregate_annual_data(year: str) -> dict[str, Any]:
    """聚合所有模块数据生成年度报告概览。"""
    modules = [
        "heritage_item", "inheritor", "skill_record", "workshop",
        "training", "exhibition", "survey", "endangerment", "funding",
        "audit", "documentation", "restoration", "product_dev",
        "festival", "digital_archive", "cooperation", "rights",
    ]
    summary = {}
    total_confirmed = 0
    total_funding = 0.0
    endangered_count = 0

    for mod in modules:
        rows = store.rows(mod)
        confirmed = [r for r in rows if r.get("status") == "已确认"]
        total_confirmed += len(confirmed)
        summary[mod] = {
            "total": len(rows),
            "confirmed": len(confirmed),
            "pending": sum(1 for r in rows if r.get("pending")),
        }

    # 资金统计
    funding_rows = store.rows("funding")
    for r in funding_rows:
        if r.get("status") == "已确认":
            amt = r.get("拨付金额", 0)
            if isinstance(amt, (int, float)):
                total_funding += float(amt)

    # 濒危统计
    endanger_rows = store.rows("endangerment")
    for r in endanger_rows:
        if r.get("status") == "已确认" and r.get("濒危等级") in ("濒危", "严重濒危", "已消失"):
            endangered_count += 1

    return {
        "report_year": year,
        "total_modules": len(modules),
        "total_confirmed_records": total_confirmed,
        "total_funding": total_funding,
        "endangered_items": endangered_count,
        "module_summary": summary,
    }


# ---- 修复触发规则 ----

def check_survey_triggers_restoration(survey_findings: str) -> bool:
    """田野调查发现病害相关内容时，触发修复建议。"""
    triggers = ["病害", "破损", "虫蛀", "霉变", "风化", "褪色", "开裂", "脱落", "腐朽"]
    return any(t in survey_findings for t in triggers)


def get_restoration_recommendations() -> list[dict[str, Any]]:
    """从田野调查中提取需要修复的建议列表。"""
    surveys = [r for r in store.rows("survey")
               if r.get("status") == "已确认"]
    recommendations = []
    for s in surveys:
        findings = s.get("发现内容", "")
        if check_survey_triggers_restoration(findings):
            # 检查是否已有修复记录
            existing = any(
                r.get("修复对象") == s.get("调查对象") and r.get("status") == "已确认"
                for r in store.rows("restoration")
            )
            if not existing:
                recommendations.append({
                    "survey_id": s.get("id"),
                    "target": s.get("调查对象"),
                    "location": s.get("调查地点"),
                    "findings": findings,
                    "suggested_action": "建议启动修复保护",
                })
    return recommendations


# ---- 传习班次、在读归班与换班名额规则 ----

# 换班名额凭单状态
VOUCHER_DRAFT = "草稿"
VOUCHER_PENDING = "待决"
VOUCHER_ADMITTED = "准入"
VOUCHER_REJECTED = "不准入"
VOUCHER_DONE = "已换班"
VOUCHER_WITHDRAWN = "已撤回"
# 在读归班状态
ENROLLMENT_ACTIVE = "在读"
ENROLLMENT_LEFT = "已离班"
# 传习班次状态
CLASS_OPEN = "开班中"
CLASS_ENDED = "已结束"


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _bump_version(version: Any) -> str:
    text = str(version or "v1").strip() or "v1"
    if text.startswith("v") and text[1:].isdigit():
        return f"v{int(text[1:]) + 1}"
    return "v2"


def now_text() -> str:
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_confirmed_workshops() -> list[dict[str, Any]]:
    """已确认的传习场所。"""
    return [r for r in store.rows("workshop") if r.get("status") == "已确认"]


def find_workshop(venue_name: str) -> dict[str, Any] | None:
    return next((r for r in get_confirmed_workshops()
                 if r.get("场所名称") == venue_name), None)


def workshop_capacity(venue_name: str) -> int | None:
    """场所学员容量；场所未确认时返回 None。"""
    workshop = find_workshop(venue_name)
    if workshop is None:
        return None
    return _to_int(workshop.get("学员容量"), 0)


def find_class(class_name: str, venue_name: str | None = None) -> dict[str, Any] | None:
    for row in store.rows("workshop_class"):
        if row.get("班次名称") != class_name or row.get("status") == "已撤回":
            continue
        if venue_name is not None and row.get("场所名称") != venue_name:
            continue
        return row
    return None


def class_effective_capacity(class_row: dict[str, Any]) -> int:
    """本期人数上限按场所和开课周期核算：场所学员容量与班次容量取小。

    已结束的班次不再支撑本期调入，有效容量按 0 处理。
    """
    if class_row.get("status") == CLASS_ENDED:
        return 0
    class_cap = _to_int(class_row.get("班次容量"), 0)
    site_cap = workshop_capacity(class_row.get("场所名称", ""))
    if site_cap is None:
        return class_cap
    return min(site_cap, class_cap)


def active_enrollments(
    class_name: str | None = None,
    student: str | None = None,
) -> list[dict[str, Any]]:
    """当前实际在读的归班记录。"""
    rows = [r for r in store.rows("enrollment") if r.get("status") == ENROLLMENT_ACTIVE]
    if class_name is not None:
        rows = [r for r in rows if r.get("班次名称") == class_name]
    if student is not None:
        rows = [r for r in rows if r.get("学员姓名") == student]
    return rows


def pending_vouchers(
    target_class: str | None = None,
    student: str | None = None,
) -> list[dict[str, Any]]:
    """待决换班凭单：原申请未返回前持续预占目标班席位。"""
    rows = [r for r in store.rows("class_voucher") if r.get("status") == VOUCHER_PENDING]
    if target_class is not None:
        rows = [r for r in rows if r.get("目标班次") == target_class]
    if student is not None:
        rows = [r for r in rows if r.get("学员姓名") == student]
    return rows


def class_occupancy(class_name: str) -> int:
    """硬占用：在读归班 + 已生效换班落入本班的席位。"""
    enrolled = len(active_enrollments(class_name=class_name))
    moved = sum(
        1 for r in store.rows("class_voucher")
        if r.get("目标班次") == class_name and r.get("status") == VOUCHER_DONE
    )
    return enrolled + moved


def class_reserved(class_name: str, exclude_id: int | None = None) -> int:
    """待决换班预占席位；exclude_id 用于办理时排除凭单自身。"""
    return sum(1 for r in pending_vouchers(target_class=class_name)
               if r.get("id") != exclude_id)


def class_capacity_detail(class_row: dict[str, Any]) -> dict[str, Any]:
    name = class_row.get("班次名称", "")
    site_cap = workshop_capacity(class_row.get("场所名称", ""))
    effective = class_effective_capacity(class_row)
    occupied = class_occupancy(name)
    reserved = class_reserved(name)
    return {
        "班次名称": name,
        "场所名称": class_row.get("场所名称", ""),
        "开课周期": class_row.get("开课周期", ""),
        "状态": class_row.get("status", ""),
        "场所容量": site_cap,
        "班次容量": _to_int(class_row.get("班次容量"), 0),
        "有效容量": effective,
        "硬占用": occupied,
        "待决预占": reserved,
        "剩余名额": effective - occupied - reserved,
    }


def evaluate_voucher_admission(
    student: str,
    venue: str,
    origin: str,
    target: str,
    period: str,
    exclude_id: int | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """按场所和开课周期核算换班准入，返回（是否准入、说明、容量快照）。"""
    target_class = find_class(target, venue)
    if target_class is None:
        return False, f"目标班次「{target}」在场所「{venue}」不存在或已撤回", {}
    if target_class.get("status") == CLASS_ENDED:
        return False, f"目标班次「{target}」已结束，本期不再接收调入", {}
    if target_class.get("开课周期") != period:
        return False, (f"目标班次「{target}」开课周期为「{target_class.get('开课周期')}」，"
                       f"与本期「{period}」不一致"), {}
    origin_class = find_class(origin, venue)
    if origin_class is None:
        return False, f"原班次「{origin}」在场所「{venue}」不存在或已撤回", {}
    if origin_class.get("开课周期") != period:
        return False, (f"原班次「{origin}」开课周期为「{origin_class.get('开课周期')}」，"
                       f"与本期「{period}」不一致"), {}
    if origin_class.get("status") == CLASS_ENDED:
        return False, f"原班次「{origin}」已结束，不能作为调出班次", {}
    if origin == target:
        return False, "原班次与目标班次相同，无需换班", {}
    current = active_enrollments(student=student)
    if not current:
        return False, f"学员「{student}」当前无在读归班，仅实际在读学员可办理换班", {}
    enrolled_class = current[0].get("班次名称", "")
    if enrolled_class != origin:
        return False, (f"学员「{student}」实际在读于「{enrolled_class}」，"
                       f"与申请原班次「{origin}」不符"), {}
    cap = class_effective_capacity(target_class)
    occupied = class_occupancy(target)
    reserved = class_reserved(target, exclude_id=exclude_id)
    snapshot = {"有效容量": cap, "硬占用": occupied, "待决预占": reserved}
    if occupied + reserved >= cap:
        return False, (f"目标班次「{target}」本期有效容量{cap}席，在读{occupied}人、"
                       f"待决换班预占{reserved}席，已无可用名额"), snapshot
    snapshot["占用席次"] = occupied + reserved + 1
    return True, (f"目标班次「{target}」本期有效容量{cap}席，在读{occupied}人、"
                  f"待决预占{reserved}席，本次调入占用第{occupied + reserved + 1}席"), snapshot


def next_record_number(module: str, prefix: str) -> tuple[int, str]:
    rows = store.rows(module)
    number = max((int(r.get("id", 0)) for r in rows), default=0) + 1
    return number, f"{prefix}-{number:04d}"


def apply_voucher(voucher_id: int) -> tuple[dict[str, Any] | None, str]:
    """办理换班：固化准入快照；准入则在同一事务内迁移归班并占用目标班席位。

    不准入或撤回的凭单不动原班归班，原班席位不会因响应丢失而空给第三人。
    """
    voucher = next((r for r in store.rows("class_voucher") if r.get("id") == voucher_id), None)
    if voucher is None:
        return None, "换班名额凭单不存在或已归档"
    status = voucher.get("status")
    if status == VOUCHER_DONE:
        return voucher, "该凭单已办理换班，重复办理不会再新建在读归班"
    if status == VOUCHER_WITHDRAWN:
        return voucher, "该凭单已撤回，不能办理换班"
    if status not in (VOUCHER_DRAFT, VOUCHER_PENDING, VOUCHER_ADMITTED, VOUCHER_REJECTED):
        return voucher, f"凭单当前状态「{status}」不可办理换班"

    student = voucher.get("学员姓名", "")
    venue = voucher.get("场所名称", "")
    origin = voucher.get("原班次", "")
    target = voucher.get("目标班次", "")
    period = voucher.get("开课周期", "")
    admitted, reason, snapshot = evaluate_voucher_admission(
        student, venue, origin, target, period, exclude_id=voucher_id,
    )
    history = list(voucher.get("评定履历") or [])
    history.append({
        "评定时间": now_text(),
        "准入结果": VOUCHER_ADMITTED if admitted else VOUCHER_REJECTED,
        "准入说明": reason,
        "容量快照": snapshot,
    })
    voucher["评定履历"] = history
    voucher["准入结果"] = VOUCHER_ADMITTED if admitted else VOUCHER_REJECTED
    voucher["准入说明"] = reason
    voucher["准入快照"] = snapshot
    voucher["pending"] = False
    if not admitted:
        voucher["status"] = VOUCHER_REJECTED
        return voucher, f"换班申请不准入：{reason}"

    current = active_enrollments(student=student)
    if not current:
        voucher["status"] = VOUCHER_REJECTED
        voucher["准入结果"] = VOUCHER_REJECTED
        voucher["准入说明"] = "学员已无在读归班，换班未生效"
        return voucher, "学员已无在读归班，换班未生效"
    source_enrollment = current[0]
    target_class = find_class(target, venue)
    source_enrollment["status"] = ENROLLMENT_LEFT
    source_enrollment["pending"] = False
    source_enrollment["备注说明"] = (
        str(source_enrollment.get("备注说明") or "")
        + f"[换班至「{target}」，凭单{voucher.get('凭单编号', '')}]"
    ).strip()

    enrollment_rows = store.rows("enrollment")
    new_id, code = next_record_number("enrollment", "ENRL")
    new_enrollment = {
        "id": new_id,
        "status": ENROLLMENT_ACTIVE,
        "pending": False,
        "abnormal": False,
        "学员姓名": student,
        "场所名称": venue,
        "班次名称": target,
        "开课周期": target_class.get("开课周期", period) if target_class else period,
        "归班编号": code,
        "关联凭单": voucher.get("凭单编号", ""),
        "登记编号": code,
        "负责人": voucher.get("负责人", ""),
        "生效版本": "v1",
        "备注说明": f"凭换班名额凭单「{voucher.get('凭单编号', '')}」由「{origin}」调入",
    }
    enrollment_rows.append(new_enrollment)
    voucher["status"] = VOUCHER_DONE
    voucher["关联归班"] = code
    return voucher, (f"换班已生效：学员「{student}」由「{origin}」调入「{target}」，"
                     f"原班席位已按实际结果释放，目标班占用第{snapshot.get('占用席次')}席")


def change_class_capacity(
    class_row: dict[str, Any], new_capacity: Any
) -> tuple[dict[str, Any] | None, str]:
    """缩减/上调班次容量；不能低于当前硬占用，待决凭单预占仍受新容量约束。"""
    capacity = _to_int(new_capacity, default=-1)
    if capacity < 0:
        return None, "班次容量须为不小于 0 的整数"
    if class_row.get("status") == CLASS_ENDED:
        return None, "班次已结束，容量不再变更"
    name = class_row.get("班次名称", "")
    hard_used = class_occupancy(name)
    if capacity < hard_used:
        return None, (f"班次「{name}」当前在读与已生效换班共{hard_used}人，"
                      f"容量不能缩减到{capacity}以下")
    old_capacity = _to_int(class_row.get("班次容量"), 0)
    class_row["班次容量"] = capacity
    effective = class_effective_capacity(class_row)
    class_row["有效容量"] = effective
    class_row["容量变更"] = (
        str(class_row.get("容量变更") or "")
        + f"[{now_text()}] 班次容量 {old_capacity}→{capacity}，有效容量 {effective}；"
    ).strip()
    class_row["生效版本"] = _bump_version(class_row.get("生效版本"))
    return class_row, (f"班次「{name}」容量已调整为{capacity}，本期有效容量{effective}席；"
                       f"待决换班申请将按新容量重新核算")


def validate_voucher_for_training(
    voucher_no: str, student: str, period: str
) -> str | None:
    """授徒台账关联换班凭单时：凭单须已生效，学员与学习周期须一致。"""
    if not voucher_no:
        return None
    voucher = next((r for r in store.rows("class_voucher")
                    if r.get("凭单编号") == voucher_no), None)
    if voucher is None:
        return f"换班名额凭单「{voucher_no}」不存在"
    if voucher.get("status") != VOUCHER_DONE:
        return f"换班名额凭单「{voucher_no}」尚未生效（当前状态：{voucher.get('status')}），不能关联本期台账"
    if student and voucher.get("学员姓名") != student:
        return (f"凭单「{voucher_no}」学员为「{voucher.get('学员姓名')}」，"
                f"与徒弟「{student}」不符")
    if period and voucher.get("开课周期") != period:
        return (f"凭单「{voucher_no}」学习周期为「{voucher.get('开课周期')}」，"
                f"与台账学习周期「{period}」不一致")
    return None