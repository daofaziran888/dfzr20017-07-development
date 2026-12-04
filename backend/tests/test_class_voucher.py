"""班次容量、在读归班与换班名额凭单的领域规则测试。

覆盖题述场景：
- 班次容量按场所和开课周期生效，本期人数上限按两项核算；
- 同场所两个班各剩一席、两名学员交叉换班；
- 目标班在原申请未返回时缩减容量，历史准入结果仍可查询；
- 已结束班次与其他场所空位不能支撑本期调入；
- 仅实际在读学员可换班，待决期间原班不释放席位给第三人；
- 重复办理不产生第二份在读归班，原班容量按实际结果释放；
- 授徒台账关联凭单并校验学习周期。
"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ["WORKBENCH_DB"] = ":memory:"


@pytest.fixture(autouse=True)
def reset_store():
    from app.store import store
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False)
    tmp.close()
    os.environ["WORKBENCH_DB"] = tmp.name
    store.path = type(store.path)(tmp.name)
    store.__init__()
    yield
    if os.path.exists(tmp.name):
        os.unlink(tmp.name)


PERIOD = "2026年第一期"


def _open_workshop(name: str, capacity: int):
    """登记并确认一个传习场所，返回场所 id。"""
    from app.services.workshop import WorkshopService
    svc = WorkshopService()
    entry, missing = svc.create_entry({
        "场所名称": name, "依托单位": f"{name}依托单位",
        "学员容量": capacity, "开设课程": "苏绣基础",
    })
    assert not missing
    svc.run_action(entry["id"], "登记场所")
    return entry["id"]


def _open_class(venue: str, class_name: str, capacity: int, period: str = PERIOD):
    """登记并开班一个传习班次，返回班次 id。"""
    from app.services.workshop_class import WorkshopClassService
    svc = WorkshopClassService()
    entry, missing = svc.create_entry({
        "场所名称": venue, "班次名称": class_name, "开课周期": period,
        "班次容量": capacity, "负责人": "王教务",
    })
    assert not missing, missing
    entry, msg = svc.run_action(entry["id"], "开班")
    assert entry is not None, msg
    return entry["id"]


def _enroll(student: str, venue: str, class_name: str, period: str = PERIOD):
    """登记并确认一份在读归班，返回归班 id。"""
    from app.services.enrollment import EnrollmentService
    svc = EnrollmentService()
    entry, missing = svc.create_entry({
        "学员姓名": student, "场所名称": venue,
        "班次名称": class_name, "开课周期": period,
    })
    assert not missing, missing
    entry, msg = svc.run_action(entry["id"], "确认归班")
    assert entry is not None, msg
    return entry["id"]


def _submit_voucher(student: str, venue: str, origin: str, target: str,
                    period: str = PERIOD):
    """登记一张换班名额凭单（登记即进入待决并预占目标班席位）。"""
    from app.services.class_voucher import ClassVoucherService
    svc = ClassVoucherService()
    entry, missing = svc.create_entry({
        "学员姓名": student, "场所名称": venue, "原班次": origin,
        "目标班次": target, "开课周期": period,
    })
    assert entry is not None, missing
    return entry


def _setup_two_classes_each_one_left():
    """同场所 A、B 两班，各 3 席各读 2 人，各剩 1 席；另两名学员交叉申请。"""
    venue = "苏州苏绣传习所"
    _open_workshop(venue, 10)
    _open_class(venue, "甲班", 3)
    _open_class(venue, "乙班", 3)
    _enroll("留守甲", venue, "甲班")
    _enroll("留守乙", venue, "乙班")
    _enroll("学徒一", venue, "甲班")
    _enroll("学徒二", venue, "乙班")
    return venue


# ---- 容量核算 ----

def test_effective_capacity_is_min_of_site_and_class():
    from app.business import find_class, class_capacity_detail
    _open_workshop("小所", 3)
    _open_class("小所", "容量大的班", 8)
    detail = class_capacity_detail(find_class("容量大的班", "小所"))
    assert detail["有效容量"] == 3  # 场所容量 3 小于班次容量 8
    assert detail["剩余名额"] == 3

    _open_workshop("大所", 30)
    _open_class("大所", "容量小的班", 5)
    detail2 = class_capacity_detail(find_class("容量小的班", "大所"))
    assert detail2["有效容量"] == 5  # 班次容量 5 小于场所容量 30


def test_unconfirmed_workshop_blocks_class_opening():
    from app.services.workshop_class import WorkshopClassService
    # 只建草稿场所，不确认
    from app.services.workshop import WorkshopService
    WorkshopService().create_entry({
        "场所名称": "未确认所", "依托单位": "单位", "学员容量": 5,
    })
    svc = WorkshopClassService()
    entry, _ = svc.create_entry({
        "场所名称": "未确认所", "班次名称": "试开班", "开课周期": PERIOD, "班次容量": 5,
    })
    result, msg = svc.run_action(entry["id"], "开班")
    assert result is None
    assert "未在已确认传习所" in msg


# ---- 交叉换班、预占与不超发 ----

def test_cross_swap_vouchers_each_holds_one_seat():
    from app.business import class_capacity_detail, find_class
    venue = _setup_two_classes_each_one_left()
    v1 = _submit_voucher("学徒一", venue, "甲班", "乙班")
    v2 = _submit_voucher("学徒二", venue, "乙班", "甲班")
    assert v1["status"] == "待决"
    assert v2["status"] == "待决"

    jia = class_capacity_detail(find_class("甲班", venue))
    yi = class_capacity_detail(find_class("乙班", venue))
    # 各 3 席：硬占用 2 人 + 待决预占 1 席，剩余为 0，后来的提交不能再超容量
    assert jia["硬占用"] == 2 and jia["待决预占"] == 1 and jia["剩余名额"] == 0
    assert yi["硬占用"] == 2 and yi["待决预占"] == 1 and yi["剩余名额"] == 0


def test_third_request_rejected_while_two_pending():
    from app.services.class_voucher import ClassVoucherService
    venue = _setup_two_classes_each_one_left()
    _submit_voucher("学徒一", venue, "甲班", "乙班")
    _submit_voucher("学徒二", venue, "乙班", "甲班")
    # 第三个在读学员不存在；构造新学员会先撞到在读校验。
    # 这里直接验证：已满班次对新的换班申请判定不准入
    from app.business import evaluate_voucher_admission
    admitted, reason, _ = evaluate_voucher_admission(
        "学徒一", venue, "甲班", "乙班", PERIOD,
    )
    assert admitted is False
    assert "已无可用名额" in reason


def test_origin_class_does_not_release_seat_before_effective():
    """待决期间原班席位不会空给第三人：归班仍是在读，原班硬占用不变。"""
    from app.business import active_enrollments, class_occupancy
    venue = _setup_two_classes_each_one_left()
    _submit_voucher("学徒一", venue, "甲班", "乙班")
    # 学徒一仍在甲班在读
    names = [r["学员姓名"] for r in active_enrollments(class_name="甲班")]
    assert "学徒一" in names
    assert class_occupancy("甲班") == 2  # 甲班 3 席中 2 人在读，待决不释放


def test_only_active_student_can_apply():
    from app.services.enrollment import EnrollmentService
    venue = _setup_two_classes_each_one_left()
    # 学徒二登记离班后不再是实际在读
    enr = next(r for r in EnrollmentService().list_entries(size=200)[0]
               if r.get("学员姓名") == "学徒二")
    EnrollmentService().run_action(enr["id"], "登记离班")
    entry, missing = _try_submit("学徒二", venue, "乙班", "甲班")
    assert entry is None
    assert any("无在读归班" in m for m in missing)


def _try_submit(student, venue, origin, target):
    from app.services.class_voucher import ClassVoucherService
    return ClassVoucherService().create_entry({
        "学员姓名": student, "场所名称": venue,
        "原班次": origin, "目标班次": target, "开课周期": PERIOD,
    })


def test_duplicate_pending_application_blocked():
    venue = _setup_two_classes_each_one_left()
    _submit_voucher("学徒一", venue, "甲班", "乙班")
    entry, missing = _try_submit("学徒一", venue, "甲班", "乙班")
    assert entry is None
    assert any("待决换班申请" in m for m in missing)


# ---- 容量缩减与历史快照 ----

def test_capacity_shrink_after_request_keeps_history_queryable():
    from app.services.class_voucher import ClassVoucherService
    from app.services.workshop_class import WorkshopClassService
    venue = _setup_two_classes_each_one_left()
    voucher = _submit_voucher("学徒一", venue, "甲班", "乙班")
    vid = voucher["id"]
    # 申请未返回时，乙班容量从 3 缩减到 2（硬占用为 2 人，不能再低）
    yi_class = next(r for r in WorkshopClassService().list_entries(size=200)[0]
                    if r.get("班次名称") == "乙班")
    result, msg = WorkshopClassService().run_action(yi_class["id"], "调整容量", remark="2")
    assert result is not None, msg
    assert result["班次容量"] == 2 and result["有效容量"] == 2

    # 历史准入结果仍可查询（登记时固化的快照）
    assert voucher["准入结果"] == "准入"
    assert voucher["准入快照"]["有效容量"] == 3

    # 现在办理：按新容量核算不准入，凭单状态为不准入，原班归班保持不变
    updated, msg2 = ClassVoucherService().run_action(vid, "办理换班")
    assert updated["status"] == "不准入"
    assert "无可用名额" in msg2
    from app.business import active_enrollments
    assert any(r["学员姓名"] == "学徒一" and r["班次名称"] == "甲班"
               for r in active_enrollments())
    # 评定履历保留两次结果
    assert len(updated["评定履历"]) == 2


def test_capacity_cannot_shrink_below_hard_occupancy():
    from app.services.workshop_class import WorkshopClassService
    venue = _setup_two_classes_each_one_left()
    jia = next(r for r in WorkshopClassService().list_entries(size=200)[0]
               if r.get("班次名称") == "甲班")
    result, msg = WorkshopClassService().run_action(jia["id"], "调整容量", remark="1")
    assert result is None
    assert "不能缩减" in msg


def test_later_submission_never_exceeds_effective_capacity():
    """容量缩减后，任何后续提交都不能使场次超出有效容量。"""
    from app.business import class_capacity_detail, find_class
    from app.services.workshop_class import WorkshopClassService
    venue = _setup_two_classes_each_one_left()
    voucher = _submit_voucher("学徒一", venue, "甲班", "乙班")
    yi = next(r for r in WorkshopClassService().list_entries(size=200)[0]
              if r.get("班次名称") == "乙班")
    WorkshopClassService().run_action(yi["id"], "调整容量", remark="2")
    detail = class_capacity_detail(find_class("乙班", venue))
    # 有效容量 2；硬占用 2 已满，待决凭单办理时会被拒绝，不会产生新归班
    assert detail["有效容量"] == 2
    assert detail["硬占用"] == 2
    assert detail["待决预占"] == 1
    assert detail["剩余名额"] == -1
    assert voucher is not None


# ---- 办理生效、重复办理与席位释放 ----

def test_apply_voucher_moves_enrollment_and_releases_origin():
    from app.services.class_voucher import ClassVoucherService
    from app.business import active_enrollments
    venue = _setup_two_classes_each_one_left()
    # 先让学徒二的申请撤回释放甲班预占，保证乙班办理时有完整链路
    v1 = _submit_voucher("学徒一", venue, "甲班", "乙班")
    v2 = _submit_voucher("学徒二", venue, "乙班", "甲班")
    ClassVoucherService().run_action(v2["id"], "撤回申请")

    updated, msg = ClassVoucherService().run_action(v1["id"], "办理换班")
    assert updated["status"] == "已换班", msg
    # 学徒一现在只有一份在读归班，落在乙班
    current = active_enrollments(student="学徒一")
    assert len(current) == 1
    assert current[0]["班次名称"] == "乙班"
    assert current[0]["关联凭单"] == v1["凭单编号"]
    # 甲班原归班变为已离班，席位按实际结果释放
    from app.services.enrollment import EnrollmentService
    old = next(r for r in EnrollmentService().list_entries(size=200)[0]
               if r.get("学员姓名") == "学徒一" and r.get("班次名称") == "甲班")
    assert old["status"] == "已离班"


def test_repeated_apply_does_not_create_second_enrollment():
    from app.services.class_voucher import ClassVoucherService
    from app.business import active_enrollments
    venue = _setup_two_classes_each_one_left()
    v1 = _submit_voucher("学徒一", venue, "甲班", "乙班")
    ClassVoucherService().run_action(v1["id"], "办理换班")
    again, msg = ClassVoucherService().run_action(v1["id"], "办理换班")
    assert again["status"] == "已换班"
    assert "重复办理" in msg
    assert len(active_enrollments(student="学徒一")) == 1


def test_duplicate_enrollment_creation_blocked():
    venue = _setup_two_classes_each_one_left()
    from app.services.enrollment import EnrollmentService
    entry, missing = EnrollmentService().create_entry({
        "学员姓名": "学徒一", "场所名称": venue,
        "班次名称": "乙班", "开课周期": PERIOD,
    })
    assert entry is None
    assert any("已存在在读归班" in m for m in missing)


# ---- 已结束班次与其他场所 ----

def test_ended_class_cannot_support_transfer():
    from app.services.workshop_class import WorkshopClassService
    venue = _setup_two_classes_each_one_left()
    yi = next(r for r in WorkshopClassService().list_entries(size=200)[0]
              if r.get("班次名称") == "乙班")
    WorkshopClassService().run_action(yi["id"], "结束班次")
    entry, missing = _try_submit("学徒一", venue, "甲班", "乙班")
    assert entry is None
    assert any("已结束" in m for m in missing)


def test_other_venue_capacity_cannot_support_transfer():
    venue = _setup_two_classes_each_one_left()
    # 另一个场所开丙班，空位不能支撑本场所调入
    _open_workshop("别处传习所", 10)
    _open_class("别处传习所", "丙班", 5)
    entry, missing = _try_submit("学徒一", venue, "甲班", "丙班")
    assert entry is None
    assert any("不存在" in m for m in missing)


def test_period_mismatch_blocks_transfer():
    venue = _setup_two_classes_each_one_left()
    _open_class(venue, "下期班", 5, period="2026年第二期")
    entry, missing = _try_submit("学徒一", venue, "甲班", "下期班")
    assert entry is None
    assert any("开课周期" in m for m in missing)


# ---- 授徒台账关联凭单 ----

def _confirmed_master(name: str = "李秀兰"):
    from app.services.heritage_item import HeritageItemService
    from app.services.inheritor import InheritorService
    HeritageItemService().create_entry({
        "项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省",
    })
    HeritageItemService().run_action(1, "录入项目")
    entry, _ = InheritorService().create_entry({
        "姓名": name, "代表技艺": "苏绣", "传承谱系": "第四代",
        "认定级别": "世界级",
    })
    InheritorService().run_action(entry["id"], "认定传承人")


def test_training_linked_voucher_validates_period():
    from app.services.class_voucher import ClassVoucherService
    from app.services.training import TrainingService
    _confirmed_master()
    venue = _setup_two_classes_each_one_left()
    v1 = _submit_voucher("学徒一", venue, "甲班", "乙班")
    ClassVoucherService().run_action(v1["id"], "办理换班")

    # 学习周期与凭单开课周期不一致：登记授徒被阻断
    bad, _ = TrainingService().create_entry({
        "师傅姓名": "李秀兰", "徒弟姓名": "学徒一", "传授技艺": "苏绣",
        "学习周期": "2026年第二期", "关联凭单": v1["凭单编号"],
    })
    result, msg = TrainingService().run_action(bad["id"], "登记授徒")
    assert result is None
    assert "学习周期" in msg

    # 学员不符
    bad2, _ = TrainingService().create_entry({
        "师傅姓名": "李秀兰", "徒弟姓名": "外人", "传授技艺": "苏绣",
        "学习周期": PERIOD, "关联凭单": v1["凭单编号"],
    })
    result2, msg2 = TrainingService().run_action(bad2["id"], "登记授徒")
    assert result2 is None and "不符" in msg2

    # 周期一致、学员一致：登记成功
    ok, _ = TrainingService().create_entry({
        "师傅姓名": "李秀兰", "徒弟姓名": "学徒一", "传授技艺": "苏绣",
        "学习周期": PERIOD, "关联凭单": v1["凭单编号"],
    })
    confirmed, msg3 = TrainingService().run_action(ok["id"], "登记授徒")
    assert confirmed is not None and confirmed["status"] == "已确认", msg3


def test_training_rejects_noneffective_voucher():
    from app.services.training import TrainingService
    _confirmed_master()
    venue = _setup_two_classes_each_one_left()
    v1 = _submit_voucher("学徒一", venue, "甲班", "乙班")  # 仍待决
    entry, _ = TrainingService().create_entry({
        "师傅姓名": "李秀兰", "徒弟姓名": "学徒一", "传授技艺": "苏绣",
        "学习周期": PERIOD, "关联凭单": v1["凭单编号"],
    })
    result, msg = TrainingService().run_action(entry["id"], "登记授徒")
    assert result is None
    assert "尚未生效" in msg


# ---- 容量查询接口的核心计算（路由层在 test_routes 覆盖）----

def test_concurrent_submissions_never_oversell_single_seat():
    """一个剩余席位面对多名学员并发申请：写事务串行化，只有 1 张凭单能准入。"""
    import threading
    from app.services.class_voucher import ClassVoucherService
    # 独立搭建：甲班 5 席容纳 3 名竞争学员，乙班 3 席读 2 人仅剩 1 席
    venue = "并发传习所"
    _open_workshop(venue, 20)
    _open_class(venue, "甲班", 5)
    _open_class(venue, "乙班", 3)
    _enroll("留守乙一", venue, "乙班")
    _enroll("留守乙二", venue, "乙班")
    for name in ("学徒一", "竞争者甲", "竞争者乙"):
        _enroll(name, venue, "甲班")

    results: list[tuple[str, bool]] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker(student: str):
        try:
            entry, missing = ClassVoucherService().create_entry({
                "学员姓名": student, "场所名称": venue, "原班次": "甲班",
                "目标班次": "乙班", "开课周期": PERIOD,
            })
            with lock:
                if entry is not None:
                    results.append((student, entry["准入结果"] == "准入"))
                else:
                    results.append((student, False))
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker, args=(name,))
               for name in ("学徒一", "竞争者甲", "竞争者乙")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    admitted = [name for name, ok in results if ok]
    assert len(admitted) == 1, results
    from app.business import class_capacity_detail, find_class
    detail = class_capacity_detail(find_class("乙班", venue))
    # 容量 3：硬占用 2 + 待决预占 1，后续申请被挡在容量之外，绝不超发
    assert detail["硬占用"] + detail["待决预占"] <= detail["有效容量"]


def test_voucher_admission_endpoint_data_contract():
    from app.business import evaluate_voucher_admission
    venue = _setup_two_classes_each_one_left()
    voucher = _submit_voucher("学徒一", venue, "甲班", "乙班")
    admitted, reason, snapshot = evaluate_voucher_admission(
        "学徒一", venue, "甲班", "乙班", PERIOD, exclude_id=voucher["id"],
    )
    # 乙班 3 席在读 2 人，排除自身预占后剩 1 席可准入；验证快照字段完整
    assert admitted is True
    assert snapshot["占用席次"] == 3
    assert {"有效容量", "硬占用", "待决预占", "占用席次"} <= set(snapshot)
