"""Per-project test profile: everything product-specific, kept as data so the PIOS core stays generic.

A person fills this in once per project: where the app's API lives, which third-party sandbox hosts may
receive test writes, the product's own error messages, how the demo sign-in button is labelled, the
module list, and the business rules (formulas) that define expected results. Formulas use a small
arithmetic language checked against a whitelist and evaluated by walking the syntax tree (never eval).
A check whose rule is missing, unsourced or lacks an input is reported as "needs a defined expectation"
instead of guessing.
"""
from __future__ import annotations

import ast
import re
from urllib.parse import urlparse

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

PROFILE_SETTING = "test_profile"
VALUE_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
REQUEST_PATH = re.compile(r"/(?!/)[A-Za-z0-9._~!$&'()*+,;=:@%/-]{0,199}")
MAX_FORMULA = 400
FUNCTIONS = {"max": max, "min": min, "abs": abs, "round": round}
_BIN_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
            ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b}
_COMPARE = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
            ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}
_ALLOWED = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name,
            ast.Constant, ast.Load, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, *_BIN_OPS, *_COMPARE)


class ProfileError(ValueError):
    """Raised when a profile or formula is invalid. The message is safe to show to the user."""


class MissingValue(Exception):
    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def bare_origin(value: str, what: str) -> str:
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password \
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError(f"{what} must be just a scheme and host, for example https://api.example.com")
    return f"{parsed.scheme}://{parsed.netloc}"


def formula_names(formula: str) -> list[str]:
    """Validates a formula and returns the value names it needs, in order of first use."""
    if not formula or not formula.strip():
        raise ProfileError("A formula is required")
    if len(formula) > MAX_FORMULA:
        raise ProfileError(f"A formula must be {MAX_FORMULA} characters or fewer")
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as exc:
        raise ProfileError(f"Formula is not valid: {exc.msg}") from exc
    names: list[str] = []
    for node in sorted(ast.walk(tree), key=lambda item: (getattr(item, "lineno", 0), getattr(item, "col_offset", -1))):
        if not isinstance(node, _ALLOWED):
            raise ProfileError(f"Formulas may use numbers, names, + - * / %, comparisons, and/or/not, "
                               f"'x if condition else y' and {', '.join(FUNCTIONS)}; '{type(node).__name__}' is not allowed")
        if isinstance(node, ast.Constant) and (isinstance(node.value, str) or node.value is None):
            raise ProfileError("Formulas may only contain numbers, not text")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS or node.keywords:
                raise ProfileError(f"Only these functions are allowed: {', '.join(FUNCTIONS)}")
        if isinstance(node, ast.Name) and node.id not in FUNCTIONS:
            if not VALUE_NAME.fullmatch(node.id):
                raise ProfileError(f"Value name '{node.id}' must use lowercase letters, digits and underscores")
            if node.id not in names:
                names.append(node.id)
    return names


def _number(name: str, value: object) -> float | bool:
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            pass
    raise ProfileError(f"Value '{name}' is {value!r}, which is not a number")


def evaluate_formula(formula: str, values: dict[str, object]) -> float | bool:
    """Evaluates a whitelisted formula. Raises MissingValue for an unknown name, ProfileError for bad input."""
    formula_names(formula)

    def walk(node: ast.AST):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in values or values[node.id] is None:
                raise MissingValue(node.id)
            return _number(node.id, values[node.id])
        if isinstance(node, ast.UnaryOp):
            operand = walk(node.operand)
            return not operand if isinstance(node.op, ast.Not) else (-operand if isinstance(node.op, ast.USub) else +operand)
        if isinstance(node, ast.BinOp):
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
                raise ProfileError("The formula divides by zero for these values")
            return _BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                return all(walk(value) for value in node.values)
            return any(walk(value) for value in node.values)
        if isinstance(node, ast.Compare):
            left = walk(node.left)
            for op, comparator in zip(node.ops, node.comparators):
                right = walk(comparator)
                if not _COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return walk(node.body) if walk(node.test) else walk(node.orelse)
        if isinstance(node, ast.Call):
            args = [walk(arg) for arg in node.args]
            return FUNCTIONS[node.func.id](*args)
        raise ProfileError(f"'{type(node).__name__}' is not allowed in a formula")

    return walk(ast.parse(formula.strip(), mode="eval"))


class CalcRule(BaseModel):
    # A business rule approved by a person. source points at the requirement it comes from; a rule
    # without a source is treated as unconfirmed and never produces a PASS or FAIL.
    name: str = Field(min_length=1, max_length=40)
    formula: str = Field(min_length=1, max_length=MAX_FORMULA)
    description: str = Field(default="", max_length=300)
    source: str = Field(default="", max_length=300)
    tolerance: float = Field(default=0, ge=0, le=1_000_000)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not VALUE_NAME.fullmatch(value):
            raise ValueError("Rule name uses lowercase letters, digits and underscores, for example net_pnl")
        return value

    @field_validator("formula")
    @classmethod
    def _formula(cls, value: str) -> str:
        try:
            formula_names(value)
        except ProfileError as exc:
            raise ValueError(str(exc)) from exc
        return value.strip()

    @field_validator("source", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class TestProfile(BaseModel):
    __test__ = False

    # The app's API host when it differs from the screens. Must be on the same site as the environment URL.
    api_origin: str | None = Field(default=None, max_length=120)
    # Third-party test/sandbox hosts (payment or broker sandboxes) that may receive writes in full mode.
    sandbox_origins: list[str] = Field(default_factory=list, max_length=10)
    # The product's own error messages; any of them on screen fails a step.
    error_texts: list[str] = Field(default_factory=list, max_length=20)
    # Same-site POST paths a person confirmed only load data (list searches, dashboard refreshes). Let through in every mode.
    read_requests: list[str] = Field(default_factory=list, max_length=30)
    # Same-site paths a person confirmed the test does not need (analytics beacons). Still blocked, but no longer reported.
    ignored_requests: list[str] = Field(default_factory=list, max_length=30)
    # Label of the button that opens the demo-account list on the sign-in screen.
    demo_sign_in_button: str | None = Field(default=None, max_length=80)
    modules: list[str] = Field(default_factory=list, max_length=100)
    rules: list[CalcRule] = Field(default_factory=list, max_length=100)

    @field_validator("api_origin")
    @classmethod
    def _api_origin(cls, value: str | None) -> str | None:
        return bare_origin(value, "API origin") if value and value.strip() else None

    @field_validator("sandbox_origins")
    @classmethod
    def _sandboxes(cls, values: list[str]) -> list[str]:
        origins = []
        for value in values:
            if not value.strip():
                continue
            origin = bare_origin(value, "A sandbox host")
            host = urlparse(origin).hostname or ""
            if origin.startswith("http://") and host not in {"localhost", "127.0.0.1"}:
                raise ValueError("Sandbox hosts must use https")
            origins.append(origin)
        return list(dict.fromkeys(origins))

    @field_validator("read_requests", "ignored_requests")
    @classmethod
    def _request_paths(cls, values: list[str]) -> list[str]:
        paths = []
        for value in values:
            path = value.strip()
            if not path:
                continue
            if not REQUEST_PATH.fullmatch(path):
                raise ValueError(f"'{path[:60]}' is not a same-site path such as /get-installations (no host or query)")
            paths.append(path)
        return list(dict.fromkeys(paths))

    @field_validator("error_texts", "modules")
    @classmethod
    def _texts(cls, values: list[str]) -> list[str]:
        cleaned = [value.strip() for value in values if value.strip()]
        if any(len(value) > 200 for value in cleaned):
            raise ValueError("Each entry must be 200 characters or fewer")
        return list(dict.fromkeys(cleaned))

    @field_validator("demo_sign_in_button")
    @classmethod
    def _button(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @model_validator(mode="after")
    def _unique_rules(self) -> "TestProfile":
        names = [rule.name for rule in self.rules]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError(f"Rule names must be unique: {', '.join(duplicates)}")
        return self

    def rule(self, name: str) -> CalcRule | None:
        return next((rule for rule in self.rules if rule.name == name), None)


def parse_profile(raw: object) -> TestProfile:
    try:
        return TestProfile.model_validate(raw or {})
    except ValidationError as exc:
        error = exc.errors()[0]
        where = ".".join(str(part) for part in error.get("loc", ()))
        message = error["msg"].replace("Value error, ", "")
        raise ProfileError(f"{where}: {message}" if where else message) from exc
