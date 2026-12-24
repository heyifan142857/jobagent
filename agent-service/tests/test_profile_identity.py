"""Tests for per-person profile user id resolution."""

from app.profile_identity import (
    infer_name_from_resume,
    is_distinct_person_name,
    profile_user_id_for_name,
    resolve_profile_user_id,
)


def test_profile_user_id_for_distinct_name():
    uid = profile_user_id_for_name("李婧怡")
    assert uid.startswith("person:")
    assert uid != "default-user"
    assert profile_user_id_for_name("同学") == "default-user"


def test_infer_name_from_resume_first_line():
    text = "李婧怡\n手机：13900001111\n求职意向：前端工程师"
    assert infer_name_from_resume(text) == "李婧怡"


def test_resolve_profile_user_id_from_context():
    ctx = {
        "profile_user_id": "person:%E6%9D%8E%E5%A9%A7%E6%80%A1",
        "candidate": {"name": "同学"},
    }
    assert resolve_profile_user_id(context=ctx) == "person:%E6%9D%8E%E5%A9%A7%E6%80%A1"


def test_is_distinct_person_name_rejects_generic():
    assert not is_distinct_person_name("同学")
    assert is_distinct_person_name("王磊")
