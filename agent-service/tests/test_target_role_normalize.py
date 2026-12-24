from app.target_role_normalize import normalize_target_role


def test_normalize_target_role_balances_ascii_paren() -> None:
    assert normalize_target_role("前端工程师(React") == "前端工程师(React)"


def test_normalize_target_role_counts_fullwidth_paren() -> None:
    assert normalize_target_role("前端工程师（React") == "前端工程师（React)"


def test_normalize_target_role_no_change_when_balanced() -> None:
    assert normalize_target_role("Java 后端") == "Java 后端"
