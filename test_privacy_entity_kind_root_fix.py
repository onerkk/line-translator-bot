"""Masked names keep their entity kind (2026-12-10 佳東 customer screenshot)."""
import translation_brief
import translation_privacy as tp


def test_customer_placeholder_carries_kind():
    env = tp.mask_sensitive_text(
        "佳東因為品質異常退貨回來",
        extra_literals=["佳東"],
        literal_kinds={"佳東": "customer_name"},
        enabled=True,
    )
    (placeholder,) = env.mapping
    assert env.categories[placeholder] == "customer_name"
    # The provider sees a readable token that says it is a customer.
    assert translation_brief.readable_tokens(env)[placeholder] == "[Customer1]"
    assert "佳東" not in env.masked


def test_unknown_literal_defaults_to_generic_name():
    env = tp.mask_sensitive_text("秋情贊助", extra_literals=["秋情"], enabled=True)
    (placeholder,) = env.mapping
    assert env.categories[placeholder] == "protected_name"
    assert tp.restore_sensitive_text(env.masked, env) == "秋情贊助"


def test_app_classifies_storage_customer():
    import app
    names = app.collect_visible_protected_names("佳東因為品質異常退貨回來")
    assert "佳東" in names
    assert app.protected_name_kinds(names).get("佳東") == "customer_name"
