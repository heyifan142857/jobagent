"""对话内模拟面试：用户用语义话术结束场景（非精确短语列表）。"""

from app.services.interview_chat_bridge import user_requests_exit_interview


def test_exit_interview_mianmians_jieshu_variants():
    assert user_requests_exit_interview("面试结束")
    assert user_requests_exit_interview("面试结束。")
    assert user_requests_exit_interview(" 面试结束 ")
    assert user_requests_exit_interview("我想面试结束了")


def test_exit_interview_other_short_intents():
    assert user_requests_exit_interview("结束面试")
    assert user_requests_exit_interview("退出模拟面试")
    assert user_requests_exit_interview("今天就到这")


def test_exit_interview_not_long_answer():
    filler = "我在项目中负责核心模块，另外"
    long_msg = filler * 20 + "面试结束"
    assert len(long_msg) > 72
    assert not user_requests_exit_interview(long_msg)
