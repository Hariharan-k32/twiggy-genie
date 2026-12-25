"""Checks the submission checklist files stay present and secret-free."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_readme_covers_setup_test_logins_features_status_and_ai_usage():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for heading in ("## Run", "## Required contract", "## Test logins", "## Feature status",
                    "## Web app features", "## AI usage log", "## Deploy (Render)", "## Evals"):
        assert heading in readme, heading
    assert "https://twiggy-genie-k32.onrender.com" in readme
    # Demo accounts documented for the live web app and the eval-token contract.
    assert "demo@twiggy.dev" in readme and "TwiggyDemo123!" in readme
    assert "veg@twiggy.dev" in readme and "TwiggyVeg123!" in readme
    assert "POST /api/eval/token" in readme and "/mcp" in readme
    for tool in ("search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                 "place_order", "track_order", "cancel_order"):
        assert tool in readme, tool
    for req in ("M1", "M2", "M3", "M4", "M5", "M6", "G1", "G2", "G3"):
        assert f"| {req} " in readme, req
    # Honest results stay documented.
    assert "20/40" in readme and "12/40" in readme and "0 | 0" in readme
    assert ".env.example" in readme


def test_env_example_lists_supported_variables_without_secrets():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for name in ("BASE_URL", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "LLM_FALLBACK_MODEL",
                 "DB_PATH", "DATABASE_URL", "ENFORCE_HOURS", "RESET_CODE_KEY",
                 "RESEND_API_KEY", "BREVO_API_KEY", "RESET_HOOK_URL", "SMTP_HOST"):
        assert re.search(rf"^#?\s*{name}=", example, re.M), name
    # Placeholders only: no real provider key shapes or database passwords.
    for pattern in (r"gsk_[A-Za-z0-9]{20,}", r"sk-[A-Za-z0-9_-]{20,}", r"re_[A-Za-z0-9]{16,}",
                    r"xkeysib-[A-Za-z0-9-]{30,}",
                    r"postgres(?:ql)?://(?!USER:PASSWORD@)[^\s:]+:[^\s@]+@",
                    r"AKIA[0-9A-Z]{16}", r"napi_[A-Za-z0-9_-]{20,}"):
        assert not re.search(pattern, example), pattern
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", ".env.local", ".neon"):
        assert entry in ignored, entry
    assert ".env.example" not in ignored


def test_architecture_has_diagram_data_model_decisions_and_tradeoffs():
    arch = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
    for heading in ("## Data model", "## Decisions", "## Trade-offs", "## Limits"):
        assert heading in arch, heading
    # ASCII architecture diagram and data-flow arrows.
    assert "--SSE-->" in arch and "--MCP" in arch and "app/shop.py" in arch
    for table in ("restaurants", "dishes", "users", "tokens", "cart", "orders", "confirmations",
                  "group_orders", "group_members", "group_items", "favorites", "order_ratings",
                  "password_reset", "password_reset_guard"):
        assert f"`{table}(" in arch or f"`{table}" in arch, table


def test_server_keeps_required_mcp_tool_names_and_eval_token():
    server = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    assert "def search_restaurants(" in server
    assert '@mcp.custom_route("/api/eval/token", methods=["POST"])' in server
    for tool in ("search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                 "place_order", "track_order", "cancel_order"):
        assert f"def {tool}(" in server, tool
    assert "confirm_high_value" in server and "confirmation_id" in server
