"""班次容量与换班名额凭单的 HTTP 集成测试。"""
from __future__ import annotations

import pytest


@pytest.fixture
def client(reset_store):
    from app.main import app as fastapi_app
    from fastapi.testclient import TestClient
    return TestClient(fastapi_app)


PERIOD = "2026年第一期"


def _conf(client, key, values, action=None):
    resp = client.post(f"/api/{key}", json={"values": values})
    data = resp.json()
    assert data["ok"] is True, data
    entry = data["entry"]
    if action:
        r = client.post(f"/api/{key}/{entry['id']}/actions", json={"action": action})
        assert r.json()["ok"] is True, r.json()
        entry = r.json()["entry"]
    return entry


def _build_two_classes(client):
    _conf(client, "workshop", {
        "场所名称": "苏州苏绣传习所", "依托单位": "苏绣研究所",
        "学员容量": 10, "开设课程": "苏绣",
    }, "登记场所")
    _conf(client, "workshop_class", {
        "场所名称": "苏州苏绣传习所", "班次名称": "甲班",
        "开课周期": PERIOD, "班次容量": 3,
    }, "开班")
    _conf(client, "workshop_class", {
        "场所名称": "苏州苏绣传习所", "班次名称": "乙班",
        "开课周期": PERIOD, "班次容量": 3,
    }, "开班")
    for student, class_name in [("留守甲", "甲班"), ("学徒一", "甲班"),
                                ("留守乙", "乙班"), ("学徒二", "乙班")]:
        _conf(client, "enrollment", {
            "学员姓名": student, "场所名称": "苏州苏绣传习所",
            "班次名称": class_name, "开课周期": PERIOD,
        }, "确认归班")


def test_class_capacity_endpoint(client):
    _build_two_classes(client)
    resp = client.get("/api/business/class-capacity",
                      params={"class_name": "甲班", "venue": "苏州苏绣传习所"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["有效容量"] == 3
    assert data["硬占用"] == 2
    assert data["剩余名额"] == 1


def test_full_swap_flow_over_http(client):
    _build_two_classes(client)
    # 两张交叉换班凭单
    v1 = _conf(client, "class_voucher", {
        "学员姓名": "学徒一", "场所名称": "苏州苏绣传习所",
        "原班次": "甲班", "目标班次": "乙班", "开课周期": PERIOD,
    })
    v2 = _conf(client, "class_voucher", {
        "学员姓名": "学徒二", "场所名称": "苏州苏绣传习所",
        "原班次": "乙班", "目标班次": "甲班", "开课周期": PERIOD,
    })
    assert v1["status"] == "待决" and v2["status"] == "待决"

    # 容量查询可见待决预占
    detail = client.get("/api/business/class-capacity",
                        params={"class_name": "乙班", "venue": "苏州苏绣传习所"}).json()
    assert detail["待决预占"] == 1 and detail["剩余名额"] == 0

    # 撤回学徒二的申请后，学徒一办理换班生效
    r = client.post(f"/api/class_voucher/{v2['id']}/actions", json={"action": "撤回申请"})
    assert r.json()["ok"] is True
    r = client.post(f"/api/class_voucher/{v1['id']}/actions", json={"action": "办理换班"})
    body = r.json()
    assert body["ok"] is True, body
    assert body["entry"]["status"] == "已换班"

    # 准入结果查询接口：历史快照与当前重算都在
    adm = client.get(f"/api/business/voucher-admission/{v1['id']}").json()
    assert adm["ok"] is True
    assert adm["历史准入结果"] == "准入"
    assert adm["凭单状态"] == "已换班"
    assert isinstance(adm["评定履历"], list) and adm["评定履历"]

    # 学徒一只有一份在读归班，落在乙班
    rows = client.get("/api/enrollment", params={"学员姓名": "学徒一", "size": 200}).json()
    active = [r for r in rows["items"] if r["status"] == "在读"]
    assert len(active) == 1 and active[0]["班次名称"] == "乙班"
    assert active[0]["关联凭单"] == v1["凭单编号"]


def test_capacity_shrink_then_reject_over_http(client):
    _build_two_classes(client)
    v1 = _conf(client, "class_voucher", {
        "学员姓名": "学徒一", "场所名称": "苏州苏绣传习所",
        "原班次": "甲班", "目标班次": "乙班", "开课周期": PERIOD,
    })
    classes = client.get("/api/workshop_class", params={"size": 200}).json()["items"]
    yi = next(c for c in classes if c["班次名称"] == "乙班")
    # 容量 3 -> 2，乙班已读满 2 人，凭单办理应被拒
    r = client.post(f"/api/workshop_class/{yi['id']}/actions",
                    json={"action": "调整容量", "remark": "2"})
    assert r.json()["ok"] is True
    r = client.post(f"/api/class_voucher/{v1['id']}/actions", json={"action": "办理换班"})
    body = r.json()
    assert body["ok"] is False
    assert body["entry"]["status"] == "不准入"
    # 历史准入结果仍可查询：登记时的首次评定（履历首条）保留容量 3 的准入结论
    adm = client.get(f"/api/business/voucher-admission/{v1['id']}").json()
    first = adm["评定履历"][0]
    assert first["准入结果"] == "准入"
    assert first["容量快照"]["有效容量"] == 3
    # 最近一次办理已按缩减后的容量核算为不准入
    assert adm["历史准入结果"] == "不准入"
    assert adm["办理时容量快照"]["有效容量"] == 2
    assert adm["当前重算准入"] == "不准入"


def test_invalid_capacity_adjustment_over_http(client):
    _build_two_classes(client)
    classes = client.get("/api/workshop_class", params={"size": 200}).json()["items"]
    jia = next(c for c in classes if c["班次名称"] == "甲班")
    r = client.post(f"/api/workshop_class/{jia['id']}/actions",
                    json={"action": "调整容量", "remark": "1"})
    assert r.json()["ok"] is False
    assert "不能缩减" in r.json()["message"]


def test_training_with_voucher_over_http(client):
    # 项目 -> 传承人
    _conf(client, "heritage_item", {
        "项目名称": "苏绣", "所属类别": "传统美术", "申报地区": "江苏省",
    }, "录入项目")
    master = _conf(client, "inheritor", {
        "姓名": "李秀兰", "代表技艺": "苏绣", "传承谱系": "第四代",
        "认定级别": "世界级",
    }, "认定传承人")
    assert master["status"] == "已确认"

    _build_two_classes(client)
    v1 = _conf(client, "class_voucher", {
        "学员姓名": "学徒一", "场所名称": "苏州苏绣传习所",
        "原班次": "甲班", "目标班次": "乙班", "开课周期": PERIOD,
    })
    client.post(f"/api/class_voucher/{v1['id']}/actions", json={"action": "办理换班"})

    # 学习周期不符 -> 登记授徒被阻断
    bad = _conf(client, "training", {
        "师傅姓名": "李秀兰", "徒弟姓名": "学徒一", "传授技艺": "苏绣",
        "学习周期": "2026年第二期", "关联凭单": v1["凭单编号"],
    })
    r = client.post(f"/api/training/{bad['id']}/actions", json={"action": "登记授徒"})
    assert r.json()["ok"] is False

    # 周期一致 -> 登记成功
    good = _conf(client, "training", {
        "师傅姓名": "李秀兰", "徒弟姓名": "学徒一", "传授技艺": "苏绣",
        "学习周期": PERIOD, "关联凭单": v1["凭单编号"],
    })
    r = client.post(f"/api/training/{good['id']}/actions", json={"action": "登记授徒"})
    assert r.json()["ok"] is True
    assert r.json()["entry"]["status"] == "已确认"


def test_duplicate_enrollment_rejected_over_http(client):
    _build_two_classes(client)
    resp = client.post("/api/enrollment", json={"values": {
        "学员姓名": "学徒一", "场所名称": "苏州苏绣传习所",
        "班次名称": "乙班", "开课周期": PERIOD,
    }})
    data = resp.json()
    assert data["ok"] is False
    assert "已存在在读归班" in data["message"]


def test_workshop_classes_filter_over_http(client):
    _build_two_classes(client)
    resp = client.get("/api/business/workshop-classes",
                      params={"venue": "苏州苏绣传习所", "period": PERIOD})
    data = resp.json()
    assert len(data) == 2
    assert all(item["有效容量"] == 3 for item in data)
