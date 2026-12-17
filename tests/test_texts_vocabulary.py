"""Словник текстів бота: слова, яких люди бачити не мають, і чим їх замінити.

Перевіряє всі рядкові літерали в texts.py і keyboards.py — константи, тексти
всередині функцій, f-рядки, підписи кнопок. Коментарі й docstring-и не чіпає:
вони для розробника. Нове правило — один рядок у FORBIDDEN.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = [ROOT / "app" / "texts.py", ROOT / "app" / "keyboards.py"]

# шаблон (без урахування регістру) → що писати натомість
FORBIDDEN = {
    # бот питає відділення чи поштомат НП, а не домашню адресу
    r"адрес": "«дані Нової пошти» (кнопка — «✏️ Пошта»)",
}


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _strings(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            yield node.lineno, node.value


def test_texts_use_agreed_vocabulary():
    found = []
    for path in FILES:
        for lineno, value in _strings(path):
            for pattern, instead in FORBIDDEN.items():
                if re.search(pattern, value, re.IGNORECASE):
                    found.append(f"{path.name}:{lineno}: «{value.strip()[:60]}» → пиши {instead}")
    assert found == [], "\n".join(found)
