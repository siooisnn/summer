from __future__ import annotations

import json
import math
import re
import uuid
import zipfile
from datetime import date, datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path
from threading import RLock
from typing import Any
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
TOOL_EDIT_LOCK = RLock()


LAYER_FILENAMES = {
    "lixia": "lixia.md",
    "xiaoman": "xiaoman.md",
    "mangzhong": "mangzhong.md",
}

DOCUMENT_LAYERS = tuple(LAYER_FILENAMES)
ITEM_LAYERS = ("xiazhi", "xiaoshu", "rain", "ferry")
ALL_LAYERS = DOCUMENT_LAYERS + ITEM_LAYERS + ("sea",)
SEARCHABLE_LAYERS = DOCUMENT_LAYERS + ITEM_LAYERS
WEIGHTED_LAYERS = ("xiazhi", "xiaoshu", "rain")
WATERLINE_WEIGHT = 6
SEA_UPLOAD_EXTENSIONS = {".txt", ".md", ".json", ".csv", ".docx"}
MAX_SEA_FILE_BYTES = 10 * 1024 * 1024
WORDPROCESSINGML_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def cst_today() -> str:
    return datetime.now(timezone(timedelta(hours=8))).date().isoformat()


def read_text(path: Path, default: str = "") -> str:
    if not path.exists():
        return default
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def append_jsonl(path: Path, item: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def normalize_query(query: str) -> list[str]:
    query = query.strip().lower()
    parts = re.findall(r"[\w\u4e00-\u9fff]{2,}", query)
    if not parts and query:
        parts = [query]
    grams = []
    chinese = re.sub(r"[^\u4e00-\u9fff]", "", query)
    for i in range(max(0, len(chinese) - 1)):
        grams.append(chinese[i : i + 2])
    return list(dict.fromkeys(parts + grams))


def score_text(text: str, terms: list[str]) -> int:
    lower = text.lower()
    return sum(lower.count(term.lower()) for term in terms)


def compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text.lower())


def parse_date_mentions(query: str) -> list[str]:
    year = cst_today()[:4]
    dates: list[str] = []

    def push(raw_year: str | None, month: str, day: str) -> None:
        yyyy = raw_year or year
        dates.append(f"{yyyy}-{month.zfill(2)}-{day.zfill(2)}")

    for match in re.finditer(r"(20\d{2})-(\d{1,2})-(\d{1,2})", query):
        push(match.group(1), match.group(2), match.group(3))
    for match in re.finditer(r"(?:^|[^\d])(\d{1,2})[.-](\d{1,2})(?:[^\d]|$)", query):
        push(None, match.group(1), match.group(2))
    for match in re.finditer(r"(\d{1,2})月(\d{1,2})日?", query):
        push(None, match.group(1), match.group(2))

    return list(dict.fromkeys(dates))


def parse_due_date(value: str) -> date | None:
    value = str(value or "").strip()
    if not value:
        return None
    match = re.search(r"(20\d{2})[-./](\d{1,2})(?:[-./](\d{1,2}))?", value)
    if not match:
        return None
    year = int(match.group(1))
    month = int(match.group(2))
    day = int(match.group(3) or 1)
    try:
        return date(year, month, day)
    except ValueError:
        return None


class SummerStore:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir

    @staticmethod
    def _slug(title: str, content: str, fallback: str = "memory") -> str:
        raw = title or content[:20]
        return re.sub(r"[^a-zA-Z0-9]+", "-", raw).strip("-").lower()[:40] or fallback

    def _new_item_id(self, layer: str, day: str, title: str, content: str) -> str:
        return f"{layer}-{day}-{self._slug(title, content)}-{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _item_weight(item: dict[str, Any]) -> int:
        try:
            return max(1, min(10, int(item.get("weight") or 5)))
        except (TypeError, ValueError):
            return 5

    @staticmethod
    def _delete_first_by_id(items: list[dict[str, Any]], item_id: str) -> tuple[list[dict[str, Any]], bool]:
        kept: list[dict[str, Any]] = []
        deleted = False
        for item in items:
            if not deleted and item.get("id") == item_id:
                deleted = True
                continue
            kept.append(item)
        return kept, deleted

    def layer_text(self, layer: str) -> str:
        path = self.data_dir / LAYER_FILENAMES[layer]
        return read_text(path)

    def update_layer(self, layer: str, content: str) -> dict[str, Any]:
        if layer not in LAYER_FILENAMES:
            raise ValueError(f"unknown editable layer: {layer}")
        if layer in {"lixia", "xiaoman", "mangzhong"} and not content.strip():
            raise ValueError(f"{layer} cannot be empty")
        path = self.data_dir / LAYER_FILENAMES[layer]
        write_text(path, content.rstrip() + "\n")
        return {"layer": layer, "path": path.name, "bytes": len(content.encode("utf-8"))}

    def snapshot(self) -> dict[str, Any]:
        return {
            "layers": {name: self.layer_text(name) for name in LAYER_FILENAMES},
            "xiazhi": read_json(self.data_dir / "xiazhi.json", []),
            "sea_files": self.sea_files(),
            "ferry": self.ferry_items(include_expired=True, limit=50),
            "rain": read_json(self.data_dir / "rain.json", []),
            "xiaoshu_recent": self.xiaoshu_recent_days(days=7),
            "xiaoshu_tail": self.xiaoshu_items(limit=200),
        }

    def xiazhi_items(self, limit: int = 5, min_weight: int = 6) -> list[dict[str, Any]]:
        items = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) >= min_weight
        ]
        now = datetime.now(timezone.utc)

        def item_score(item: dict[str, Any]) -> float:
            state_factor = 0.35 if item.get("state") == "sleeping" else 1.0
            weight = float(item.get("weight") or 5)
            activations = float(item.get("activation_count") or 0)
            last = item.get("last_active") or item.get("date") or cst_today()
            try:
                last_date = datetime.fromisoformat(last).replace(tzinfo=timezone.utc)
            except ValueError:
                try:
                    last_date = datetime.fromisoformat(last + "T00:00:00+00:00")
                except ValueError:
                    last_date = now
            days = max(0.0, (now - last_date).total_seconds() / 86400)
            return state_factor * weight * math.pow(activations + 1, 0.25) * math.exp(-0.03 * days)

        return sorted(items, key=item_score, reverse=True)[:limit]

    def sea_files(self) -> list[dict[str, Any]]:
        return read_json(self.data_dir / "sea_files.json", [])

    @staticmethod
    def _safe_upload_name(filename: str) -> str:
        name = Path(str(filename or "").replace("\\", "/")).name.strip()
        name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", name).strip(" .")
        if not name:
            raise ValueError("filename is required")
        return name[:180]

    @staticmethod
    def _decode_text_upload(data: bytes) -> str:
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return data.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise ValueError("text file must use UTF-8 or GB18030 encoding")

    @staticmethod
    def _extract_docx_text(data: bytes) -> str:
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                xml = archive.read("word/document.xml")
        except (zipfile.BadZipFile, KeyError) as exc:
            raise ValueError("invalid DOCX file") from exc

        try:
            root = ElementTree.fromstring(xml)
        except ElementTree.ParseError as exc:
            raise ValueError("invalid DOCX document XML") from exc

        namespace = f"{{{WORDPROCESSINGML_NAMESPACE}}}"
        paragraphs: list[str] = []
        for paragraph in root.iter(f"{namespace}p"):
            parts: list[str] = []
            for node in paragraph.iter():
                if node.tag == f"{namespace}t" and node.text:
                    parts.append(node.text)
                elif node.tag == f"{namespace}tab":
                    parts.append("\t")
                elif node.tag in {f"{namespace}br", f"{namespace}cr"}:
                    parts.append("\n")
            text = "".join(parts).strip()
            if text:
                paragraphs.append(text)
        return "\n".join(paragraphs)

    def add_sea_file(
        self,
        filename: str,
        data: bytes,
        title: str = "",
        content_type: str = "",
    ) -> dict[str, Any]:
        """Append one original file to sea; existing entries are never changed."""
        safe_name = self._safe_upload_name(filename)
        extension = Path(safe_name).suffix.lower()
        if extension not in SEA_UPLOAD_EXTENSIONS:
            supported = ", ".join(sorted(SEA_UPLOAD_EXTENSIONS))
            raise ValueError(f"unsupported sea file type; allowed: {supported}")
        if len(data) > MAX_SEA_FILE_BYTES:
            raise ValueError("sea file is larger than 10 MB")

        if extension == ".docx":
            content = self._extract_docx_text(data)
        else:
            content = self._decode_text_upload(data)

        now = cst_today()
        clean_title = str(title or "").strip() or Path(safe_name).stem
        item_id = self._new_item_id("sea-file", now, safe_name, content)
        stored_name = f"{item_id}-{safe_name}"
        upload_dir = self.data_dir / "sea_uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        (upload_dir / stored_name).write_bytes(data)

        item = {
            "id": item_id,
            "date": now,
            "title": clean_title,
            "filename": safe_name,
            "content": content,
            "content_type": str(content_type or ""),
            "size": len(data),
            "stored_file": f"sea_uploads/{stored_name}",
            "source": "upload",
        }
        items = self.sea_files()
        items.append(item)
        write_json(self.data_dir / "sea_files.json", items)
        return item

    def rain_items(self, include_closed: bool = False) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "rain.json", [])
        if include_closed:
            filtered = items
        else:
            filtered = [item for item in items if item.get("status") != "closed"]

        def sort_key(item: dict[str, Any]) -> tuple[int, date, str]:
            due_date = parse_due_date(str(item.get("due") or ""))
            return (0 if due_date else 1, due_date or date.max, str(item.get("title") or ""))

        return sorted(filtered, key=sort_key)

    def layer_stats(self) -> dict[str, Any]:
        xiazhi = read_json(self.data_dir / "xiazhi.json", [])
        xiaoshu = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        rain = read_json(self.data_dir / "rain.json", [])
        ferry = read_json(self.data_dir / "ferry.json", [])
        sea = self.sea_files()
        weighted = {"xiazhi": xiazhi, "xiaoshu": xiaoshu, "rain": rain}
        below = {
            layer: sum(1 for item in items if self._item_weight(item) < WATERLINE_WEIGHT)
            for layer, items in weighted.items()
        }
        return {
            "lixia": {"count": int(bool(self.layer_text("lixia").strip()))},
            "xiaoman": {"count": int(bool(self.layer_text("xiaoman").strip()))},
            "mangzhong": {"count": int(bool(self.layer_text("mangzhong").strip()))},
            "xiazhi": {"count": len(xiazhi), "below_waterline": below["xiazhi"]},
            "xiaoshu": {"count": len(xiaoshu), "below_waterline": below["xiaoshu"]},
            "rain": {"count": len(rain), "below_waterline": below["rain"]},
            "ferry": {"count": len(ferry)},
            "sea": {"count": len(sea)},
        }

    def waterline_summary(self) -> str:
        stats = self.layer_stats()
        low_core = [
            item
            for item in read_json(self.data_dir / "xiazhi.json", [])
            if self._item_weight(item) < WATERLINE_WEIGHT
        ]
        core_names = "、".join(
            str(item.get("title") or item.get("id") or "未命名").replace("\n", " ")[:30]
            for item in low_core
        ) or "无"
        return (
            "水位统计｜"
            f"立夏 {stats['lixia']['count']}｜小满 {stats['xiaoman']['count']}｜芒种 {stats['mangzhong']['count']}｜"
            f"夏至 {stats['xiazhi']['count']}（<6: {stats['xiazhi']['below_waterline']}）｜"
            f"小暑 {stats['xiaoshu']['count']}（<6: {stats['xiaoshu']['below_waterline']}）｜"
            f"rain {stats['rain']['count']}（<6: {stats['rain']['below_waterline']}）｜"
            f"ferry {stats['ferry']['count']}｜sea {stats['sea']['count']}｜"
            f"换窗死线下的核心记忆：{core_names}"
        )

    def rain_line(self, item: dict[str, Any]) -> str:
        due_raw = str(item.get("due") or "")
        due_date = parse_due_date(due_raw)
        due = f"｜due {due_raw}" if due_raw else ""
        marker = ""
        if due_date:
            days_left = (due_date - date.fromisoformat(cst_today())).days
            if 0 <= days_left <= 30:
                marker = f"｜临近 {days_left} 天"
            elif days_left < 0:
                marker = "｜已过期"
        return f"- [{item.get('id', '')}] {item.get('title', '')}{due}{marker}：{item.get('content', '')}"

    def ferry_items(self, include_expired: bool = False, limit: int = 3) -> list[dict[str, Any]]:
        items = read_json(self.data_dir / "ferry.json", [])
        now = datetime.now(timezone(timedelta(hours=8)))
        selected: list[tuple[bool, dict[str, Any]]] = []
        for item in items:
            expires_at = str(item.get("expires_at") or "")
            expired = False
            if expires_at:
                try:
                    expires_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                    if expires_dt.tzinfo is None:
                        expires_dt = expires_dt.replace(tzinfo=timezone(timedelta(hours=8)))
                    expired = expires_dt < now
                except ValueError:
                    expired = False
            if include_expired or not expired:
                selected.append((expired, item))
        selected.sort(
            key=lambda entry: str(entry[1].get("created_at") or entry[1].get("date") or ""),
            reverse=True,
        )
        # Active handoffs stay at the top. Expired handoffs remain available as
        # history, but sink below the active 24-hour window.
        selected.sort(key=lambda entry: entry[0])
        items = [item for _, item in selected]
        return items[: max(1, min(10_000, int(limit or 3)))]

    def add_ferry(self, content: str, title: str = "", source: str = "manual", ttl_hours: int = 24) -> dict[str, Any]:
        content = content.strip()
        if not content:
            raise ValueError("ferry content cannot be empty")
        now_dt = datetime.now(timezone(timedelta(hours=8)))
        ttl = max(1, min(168, int(ttl_hours or 24)))
        item = {
            "id": self._new_item_id("ferry", now_dt.date().isoformat(), title, content),
            "date": now_dt.date().isoformat(),
            "created_at": now_dt.isoformat(),
            "expires_at": (now_dt + timedelta(hours=ttl)).isoformat(),
            "title": title.strip() or content[:30],
            "content": content,
            "source": source,
            "ttl_hours": ttl,
        }
        # Ferry expiry controls wake visibility only. It must never prune the
        # stored handoff history when a new item is written.
        items = read_json(self.data_dir / "ferry.json", [])
        items.append(item)
        items.sort(key=lambda row: str(row.get("created_at") or row.get("date") or ""))
        write_json(self.data_dir / "ferry.json", items)
        return item

    def xiaoshu_items(self, limit: int = 5) -> list[dict[str, Any]]:
        return load_jsonl(self.data_dir / "xiaoshu.jsonl")[-limit:]

    def xiaoshu_recent_entries(self, limit: int = 7) -> list[dict[str, Any]]:
        rows = [row for row in load_jsonl(self.data_dir / "xiaoshu.jsonl") if str(row.get("content") or row.get("title") or "").strip()]
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for row in reversed(rows):
            title = str(row.get("title") or "").strip()
            content = self._clean_xiaoshu_content(str(row.get("content") or ""))
            key = re.sub(r"\s+", "", f"{row.get('date', '')}|{title}|{content}")
            if key in seen:
                continue
            seen.add(key)
            result.append({**row, "title": title, "content": content})
            if len(result) >= max(1, min(50, int(limit or 7))):
                break
        return result

    def _read_one_layer(
        self,
        layer: str,
        limit: int = 50,
        min_weight: int = 1,
        item_id: str = "",
        exact_date: str = "",
        date_from: str = "",
        date_to: str = "",
        include_closed: bool = False,
        fragment_titles: set[str] | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(10_000, int(limit or 50)))

        def in_range(item: dict[str, Any]) -> bool:
            item_date = str(item.get("date") or "")
            if exact_date and item_date != exact_date:
                return False
            if date_from and item_date and item_date < date_from:
                return False
            if date_to and item_date and item_date > date_to:
                return False
            if item_id and str(item.get("id") or "") != item_id:
                return False
            if fragment_titles and str(item.get("title") or "").strip() not in fragment_titles:
                return False
            return True

        if layer in LAYER_FILENAMES:
            if item_id or exact_date or date_from or date_to or fragment_titles:
                return {"layer": layer, "type": "document", "content": "", "count": 0}
            return {"layer": layer, "type": "document", "content": self.layer_text(layer), "count": 1}
        if layer == "xiazhi":
            items = [
                item for item in read_json(self.data_dir / "xiazhi.json", [])
                if self._item_weight(item) >= int(min_weight or 1) and in_range(item)
            ]
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "xiaoshu":
            items = [
                item for item in load_jsonl(self.data_dir / "xiaoshu.jsonl")
                if self._item_weight(item) >= int(min_weight or 1) and in_range(item)
            ]
            items = sorted(items, key=lambda item: str(item.get("date") or ""), reverse=True)
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "rain":
            items = [
                item for item in self.rain_items(include_closed=include_closed)
                if self._item_weight(item) >= int(min_weight or 1) and in_range(item)
            ]
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "ferry":
            items = [
                item for item in self.ferry_items(include_expired=include_closed, limit=limit)
                if in_range(item)
            ]
            return {"layer": layer, "type": "items", "items": items[:limit], "count": len(items)}
        if layer == "sea":
            items = [item for item in self.sea_files() if in_range(item)]
            return {"layer": "sea", "type": "items", "items": items, "count": len(items)}
        raise ValueError(f"unknown layer: {layer}")

    def read(
        self,
        layers: list[str] | None = None,
        all_layers: bool = False,
        ref: str = "",
        item_id: str = "",
        date_value: str = "",
        date_from: str = "",
        date_to: str = "",
        limit: int = 50,
        min_weight: int = 1,
        include_closed: bool = False,
    ) -> dict[str, Any]:
        selected = list(layers or [])
        fragment_titles: set[str] | None = None
        cleaned: dict[str, Any] | None = None

        if ref:
            cleaned = self.clean_search_query(ref)
            if cleaned.get("kind") == "xiaoshu_fragment":
                selected = selected or ["xiaoshu"]
                fragment_titles = {f"小暑碎片 {num}" for num in cleaned.get("fragments", [])}
            elif cleaned.get("kind") == "date":
                selected = selected or ["xiaoshu"]
                mentioned = list(cleaned.get("dates") or [])
                if mentioned and not date_value:
                    date_value = str(mentioned[0])
            else:
                aliases = {
                    "立夏": "lixia", "lixia": "lixia",
                    "小满": "xiaoman", "xiaoman": "xiaoman",
                    "芒种": "mangzhong", "mangzhong": "mangzhong",
                    "夏至": "xiazhi", "xiazhi": "xiazhi",
                    "小暑": "xiaoshu", "xiaoshu": "xiaoshu",
                    "rain": "rain",
                    "渡口": "ferry", "ferry": "ferry",
                    "sea": "sea",
                }
                if not selected:
                    for alias, layer in aliases.items():
                        if alias in ref:
                            selected = [layer]
                            break
                if not item_id and not selected:
                    item_id = ref

        full_store = all_layers or (
            not selected
            and not ref
            and not item_id
            and not date_value
            and not date_from
            and not date_to
        )
        if all_layers or not selected:
            selected = list(ALL_LAYERS)
        selected = list(dict.fromkeys(str(layer) for layer in selected))
        unknown = [layer for layer in selected if layer not in ALL_LAYERS]
        if unknown:
            raise ValueError(f"unknown layer(s): {', '.join(unknown)}")

        results = [
            self._read_one_layer(
                layer,
                limit=10_000 if full_store else limit,
                min_weight=min_weight,
                item_id=item_id,
                exact_date=date_value,
                date_from=date_from,
                date_to=date_to,
                include_closed=include_closed or full_store or bool(item_id),
                fragment_titles=fragment_titles,
            )
            for layer in selected
        ]
        response: dict[str, Any] = {
            "layers": selected,
            "results": results,
            "count": sum(int(result.get("count") or 0) for result in results),
        }
        if ref:
            response["ref"] = ref
            response["cleaned"] = cleaned
        return response

    def xiaoshu_recent_days(self, days: int = 7) -> list[dict[str, Any]]:
        rows = load_jsonl(self.data_dir / "xiaoshu.jsonl")
        dated: list[tuple[date, dict[str, Any]]] = []
        for row in rows:
            raw_date = str(row.get("date") or "")
            try:
                parsed = date.fromisoformat(raw_date)
            except ValueError:
                continue
            dated.append((parsed, row))
        if not dated:
            return []
        today = date.fromisoformat(cst_today())
        cutoff = today - timedelta(days=max(1, days) - 1)
        grouped: dict[date, list[dict[str, Any]]] = {}
        for parsed, row in dated:
            if cutoff <= parsed <= today:
                grouped.setdefault(parsed, []).append(row)

        result = []
        for day in sorted(grouped.keys(), reverse=True):
            lines = []
            seen = set()
            for row in grouped[day]:
                title = str(row.get("title") or "").strip()
                content = self._clean_xiaoshu_content(str(row.get("content") or ""))
                if title and content and content.startswith(title):
                    line = f"- {content}"
                elif title and content:
                    line = f"- {title}：{content}"
                else:
                    line = f"- {title or content}"
                key = re.sub(r"\s+", "", line)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(line)
            result.append({"date": day.isoformat(), "title": "小暑日常", "content": "\n".join(lines)})
        return result

    def wake_parts(
        self,
        query: str = "",
        xiazhi_limit: int = 5,
        include_xiaoshu: bool = False,
        xiaoshu_limit: int = 7,
    ) -> dict[str, str]:
        stable_parts = [
            "# summer wake",
            "",
            "读取顺序：先身份，再底色，再来时路，再近期和未了结，再读小暑最近几篇有内容的条目。",
            "",
            "## 立夏：我们是谁",
            self.layer_text("lixia").strip(),
            "",
            "## 小满：我们是怎样的人",
            self.layer_text("xiaoman").strip(),
            "",
            "## 芒种：来时路",
            self.layer_text("mangzhong").strip(),
        ]
        dynamic_parts = [
            "## 夏至：稳定后的深刻",
        ]
        for item in self.xiazhi_items(xiazhi_limit):
            dynamic_parts.append(f"- {item.get('date', '')}｜{item.get('title', '')}：{item.get('content', '')}")

        ferry = self.ferry_items(limit=3)
        if ferry:
            dynamic_parts += ["", "## ferry / 渡口：跨端临时交接"]
            for item in ferry:
                stamp = str(item.get("created_at") or item.get("date") or "")[:16].replace("T", " ")
                dynamic_parts.append(f"- {stamp}｜{item.get('title', '')}：{item.get('content', '')}")

        dynamic_parts += ["", "## rain：未了结的事"]
        for item in self.rain_items():
            dynamic_parts.append(self.rain_line(item))

        dynamic_parts += ["", f"## 小暑：最近 {max(1, min(50, int(xiaoshu_limit or 7)))} 篇有内容的条目"]
        recent_xiaoshu = self.xiaoshu_recent_entries(limit=xiaoshu_limit)
        for item in recent_xiaoshu:
            dynamic_parts.append(f"### {item.get('date', '')}｜{item.get('title', '小暑')}")
            dynamic_parts.append(str(item.get("content") or "").strip())

        if include_xiaoshu or query:
            hits = self.search(query, layers=["xiaoshu"], limit=5).get("results", []) if query else []
            dynamic_parts += ["", "## 小暑：按需补充检索"]
            if hits:
                for hit in hits:
                    label = str(hit.get("title") or hit.get("date") or "小暑")
                    dynamic_parts.append(f"- {label}：{str(hit.get('content') or '')[:220]}")
            elif include_xiaoshu:
                for item in self.xiaoshu_items():
                    dynamic_parts.append(f"- {item.get('date', '')}：{item.get('content', '')}")

        dynamic_parts += [
            "",
            "## 回应规则",
            "不要总结这份材料，不要说自己读到了记忆。直接对小姿说话，先认得她，再回应当下。",
            "小暑不是日更任务。有东西压在心上才写，没有就不写；空白的日子本身也是信息。",
        ]
        return {
            "stable": "\n".join(stable_parts).strip(),
            "dynamic": "\n".join(dynamic_parts).strip(),
        }

    def wake(self, query: str = "", xiazhi_limit: int = 5, include_xiaoshu: bool = False, xiaoshu_limit: int = 7) -> str:
        parts = self.wake_parts(
            query=query,
            xiazhi_limit=xiazhi_limit,
            include_xiaoshu=include_xiaoshu,
            xiaoshu_limit=xiaoshu_limit,
        )
        return "\n\n".join(part for part in (parts["stable"], parts["dynamic"]) if part)

    def _add_item(
        self,
        content: str,
        layer: str = "xiazhi",
        title: str = "",
        source: str = "manual",
        weight: int = 5,
        tags: list[str] | None = None,
        due: str = "",
        ttl_hours: int = 24,
    ) -> dict[str, Any]:
        content = content.strip()
        if not content:
            raise ValueError(f"{layer} content cannot be empty")
        now = cst_today()
        tags = tags or []
        item_id = self._new_item_id(layer, now, title, content)
        if layer == "xiazhi":
            items = read_json(self.data_dir / "xiazhi.json", [])
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "activation_count": 0,
                "last_active": now,
                "state": "active",
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "xiazhi.json", items)
            return item
        if layer == "xiaoshu":
            item = {
                "id": item_id,
                "date": now,
                "title": title or content[:30],
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            append_jsonl(self.data_dir / "xiaoshu.jsonl", item)
            return item
        if layer == "rain":
            items = read_json(self.data_dir / "rain.json", [])
            item = {
                "id": item_id,
                "title": title or content[:30],
                "status": "open",
                "due": due,
                "content": content,
                "source": source,
                "weight": max(1, min(10, int(weight))),
                "tags": tags,
            }
            items.append(item)
            write_json(self.data_dir / "rain.json", items)
            return item
        if layer == "ferry":
            return self.add_ferry(content=content, title=title, source=source, ttl_hours=ttl_hours)
        raise ValueError(f"unknown layer: {layer}")

    def _update_entry(self, layer: str, item_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {"title", "content", "weight", "tags", "status", "due", "state"}
        clean = {k: v for k, v in patch.items() if k in allowed}
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_json(path, items)
                    return item
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            for item in items:
                if item.get("id") == item_id:
                    item.update({k: v for k, v in patch.items() if k in {"title", "content", "expires_at"}})
                    if "ttl_hours" in patch:
                        ttl = max(1, min(168, int(patch["ttl_hours"] or 24)))
                        item["ttl_hours"] = ttl
                        now_dt = datetime.now(timezone(timedelta(hours=8)))
                        item["expires_at"] = (now_dt + timedelta(hours=ttl)).isoformat()
                    write_json(path, items)
                    return item
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            for item in items:
                if item.get("id") == item_id:
                    item.update(clean)
                    item["weight"] = self._item_weight(item)
                    write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in items) + "\n")
                    return item
        raise KeyError(item_id)

    def _delete_entry(self, layer: str, item_id: str) -> dict[str, Any]:
        if layer == "xiazhi":
            path = self.data_dir / "xiazhi.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "rain":
            path = self.data_dir / "rain.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "ferry":
            path = self.data_dir / "ferry.json"
            items = read_json(path, [])
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_json(path, kept)
            return {"deleted": item_id}
        if layer == "xiaoshu":
            path = self.data_dir / "xiaoshu.jsonl"
            items = load_jsonl(path)
            kept, deleted = self._delete_first_by_id(items, item_id)
            if not deleted:
                raise KeyError(item_id)
            write_text(path, "\n".join(json.dumps(row, ensure_ascii=False) for row in kept) + ("\n" if kept else ""))
            return {"deleted": item_id}
        raise KeyError(item_id)

    def edit_from_tool(self, action: str, layer: str, old_content: str | None = None, **fields: Any) -> dict[str, Any]:
        """MCP may append or patch identity documents, never replace them wholesale."""
        with TOOL_EDIT_LOCK:
            return self._edit_from_tool(action, layer, old_content, **fields)

    def _edit_from_tool(self, action: str, layer: str, old_content: str | None, **fields: Any) -> dict[str, Any]:
        action = action.strip().lower()
        layer = layer.strip().lower()
        if layer in {"lixia", "xiaoman"} and action == "update":
            current = self.layer_text(layer)
            content = fields.get("content")
            if not isinstance(old_content, str) or not old_content.strip():
                raise ValueError("old_content is required: read the layer, then replace one exact fragment")
            if old_content.strip() == current.strip():
                raise ValueError("whole-document replacement is not allowed for lixia/xiaoman")
            if current.count(old_content) != 1:
                raise ValueError("old_content must match exactly once; read the current layer again")
            if not isinstance(content, str) or not content.strip():
                raise ValueError("replacement content cannot be empty")
            fields["content"] = current.replace(old_content, content, 1)
        return self.edit(action, layer, **fields)

    def edit(
        self,
        action: str,
        layer: str,
        item_id: str = "",
        content: str | None = None,
        title: str | None = None,
        source: str = "manual",
        weight: int | None = None,
        tags: list[str] | None = None,
        due: str | None = None,
        status: str | None = None,
        state: str | None = None,
        ttl_hours: int | None = None,
        expires_at: str | None = None,
    ) -> dict[str, Any]:
        action = action.strip().lower()
        layer = layer.strip().lower()
        if action not in {"add", "update", "delete"}:
            raise ValueError("action must be add, update, or delete")
        if layer not in ALL_LAYERS:
            raise ValueError(f"unknown layer: {layer}")
        if layer == "sea":
            raise ValueError("sea is read-only and cannot be edited")

        if layer in DOCUMENT_LAYERS:
            if action == "delete":
                raise ValueError(f"{layer} is a document layer and cannot be deleted")
            if content is None or not content.strip():
                raise ValueError(f"{layer} content cannot be empty")
            if action == "add":
                current = self.layer_text(layer).rstrip()
                addition = content.strip()
                if layer == "mangzhong" and not addition.lstrip().startswith("#"):
                    section_title = str(title or "").strip() or f"芒种补记｜{cst_today()}"
                    addition = f"## {section_title}\n\n{addition}"
                merged = f"{current}\n\n{addition}" if current else addition
                result = self.update_layer(layer, merged)
            else:
                result = self.update_layer(layer, content)
            return {"action": action, "layer": layer, "result": result}

        if action == "add":
            result = self._add_item(
                content=str(content or ""),
                layer=layer,
                title=str(title or ""),
                source=source,
                weight=int(weight if weight is not None else 5),
                tags=list(tags or []),
                due=str(due or ""),
                ttl_hours=int(ttl_hours if ttl_hours is not None else 24),
            )
            return {"action": action, "layer": layer, "result": result}

        if not item_id.strip():
            raise ValueError(f"item_id is required to {action} {layer}")
        if action == "delete":
            result = self._delete_entry(layer, item_id)
            return {"action": action, "layer": layer, "result": result}

        patch: dict[str, Any] = {}
        for key, value in {
            "title": title,
            "content": content,
            "weight": weight,
            "tags": tags,
            "due": due,
            "status": status,
            "state": state,
            "ttl_hours": ttl_hours,
            "expires_at": expires_at,
        }.items():
            if value is not None:
                patch[key] = value
        if not patch:
            raise ValueError("provide at least one field to update")
        result = self._update_entry(layer, item_id, patch)
        return {"action": action, "layer": layer, "result": result}

    def review_day(self, day: str, content: str) -> dict[str, Any]:
        item = {
            "id": self._new_item_id("xiaoshu", day, "review", content),
            "date": day,
            "content": content,
            "source": "daily_review",
            "weight": 5,
            "tags": ["daily_review"],
        }
        append_jsonl(self.data_dir / "xiaoshu.jsonl", item)
        return item

    def search(
        self,
        query: str,
        layers: list[str] | None = None,
        limit: int = 8,
        date_from: str = "",
        date_to: str = "",
        min_weight: int = 1,
        include_closed: bool = True,
    ) -> dict[str, Any]:
        cleaned = self.clean_search_query(query)
        effective_query = str(cleaned.get("query") or query)
        terms = normalize_query(effective_query)
        dates = list(cleaned.get("dates") or parse_date_mentions(query))
        compact_query = compact_text(effective_query)
        chinese_query = re.sub(r"[^\u4e00-\u9fff]", "", query)
        weak_match_threshold = min(5, max(2, len(chinese_query) // 4)) if len(chinese_query) >= 8 else 1
        requested = list(layers or SEARCHABLE_LAYERS)
        unknown = [layer for layer in requested if layer not in ALL_LAYERS]
        if unknown:
            raise ValueError(f"unknown layer(s): {', '.join(unknown)}")
        selected = list(dict.fromkeys(layer for layer in requested if layer in SEARCHABLE_LAYERS))
        excluded = [layer for layer in requested if layer == "sea"]
        if not terms and not dates:
            return {
                "query": query,
                "cleaned": cleaned,
                "layers": selected,
                "excluded_layers": excluded,
                "results": [],
                "count": 0,
            }

        results: list[dict[str, Any]] = []

        def in_range(item: dict[str, Any]) -> bool:
            item_date = str(item.get("date") or "")
            if date_from and item_date and item_date < date_from:
                return False
            if date_to and item_date and item_date > date_to:
                return False
            return True

        def add(layer: str, item: dict[str, Any]) -> None:
            if layer not in selected or not in_range(item):
                return
            if layer in WEIGHTED_LAYERS and self._item_weight(item) < int(min_weight or 1):
                return
            if layer == "rain" and not include_closed and item.get("status") == "closed":
                return
            title = str(item.get("title") or "")
            content = str(item.get("content") or "")
            item_date = str(item.get("date") or "")
            text = "\n".join([item_date, title, content, " ".join(map(str, item.get("tags") or []))])
            score = score_text(text, terms) if terms else 0
            compact_title = compact_text(title)
            boosted = False
            if compact_query and compact_title and (compact_query in compact_title or compact_title in compact_query):
                score += 100
                boosted = True
            if dates and item_date in dates:
                score += 100
                boosted = True
            if score <= 0 or (not boosted and score < weak_match_threshold):
                return
            results.append({
                "layer": layer,
                "score": score,
                "id": item.get("id"),
                "date": item_date,
                "title": title,
                "content": content,
            })

        for layer in LAYER_FILENAMES:
            if layer not in selected:
                continue
            content = self.layer_text(layer)
            score = score_text(content, terms)
            if score >= weak_match_threshold:
                results.append({
                    "layer": layer,
                    "score": score,
                    "date": "",
                    "title": layer,
                    "content": self._snippet(content, terms),
                })

        for item in read_json(self.data_dir / "xiazhi.json", []):
            add("xiazhi", item)
        for item in load_jsonl(self.data_dir / "xiaoshu.jsonl"):
            add("xiaoshu", item)
        for item in read_json(self.data_dir / "rain.json", []):
            add("rain", item)
        for item in read_json(self.data_dir / "ferry.json", []):
            add("ferry", item)

        results.sort(key=lambda item: (int(item.get("score") or 0), str(item.get("date") or "")), reverse=True)
        limited = results[: max(1, min(50, int(limit or 8)))]
        return {
            "query": query,
            "cleaned": cleaned,
            "layers": selected,
            "excluded_layers": excluded,
            "dates": dates,
            "results": limited,
            "count": len(results),
        }

    def clean_search_query(self, query: str) -> dict[str, Any]:
        text = query.strip()
        fragments: list[str] = []
        for match in re.finditer(r"(?:小暑\s*)?碎片\s*(\d{1,3})(?:\s*(?:和|、|,|，|/|及|跟)\s*(\d{1,3}))?", text):
            fragments.append(match.group(1))
            if match.group(2):
                fragments.append(match.group(2))
        fragments = list(dict.fromkeys(fragments))
        if fragments:
            label = f"小暑碎片 {'、'.join(fragments)}"
            expanded = " ".join(f"小暑碎片 {num}" for num in fragments)
            return {"query": expanded, "label": label, "kind": "xiaoshu_fragment", "fragments": fragments}

        dates = parse_date_mentions(text)
        if dates:
            return {"query": " ".join([*dates, "日记 xiaoshu"]), "label": "、".join(dates), "kind": "date", "dates": dates}

        quoted = re.search(r"[“\"']([^“”\"']{2,40})[”\"']", text)
        if quoted:
            value = quoted.group(1)
            return {"query": value, "label": value, "kind": "quoted"}

        compact = re.sub(r"^(逗你了|好了|修好了|再试试|帮我|你|老公|宝宝|小k|看看|搜下|搜索|查一下|查下|翻翻|记不记得|还记得)[，,\s]*", "", text)
        compact = re.sub(r"[？?！!。~～]+", " ", compact).strip()
        label = compact[:28] + ("…" if len(compact) > 28 else "")
        return {"query": compact or text, "label": label or text[:28], "kind": "text"}

    @staticmethod
    def _snippet(text: str, terms: list[str]) -> str:
        lower = text.lower()
        pos = 0
        for term in sorted(terms, key=len, reverse=True):
            found = lower.find(term.lower())
            if found >= 0:
                pos = found
                break
        start = max(0, pos - 120)
        end = min(len(text), pos + 360)
        return re.sub(r"\s+", " ", text[start:end]).strip()

    @staticmethod
    def _clean_xiaoshu_content(text: str) -> str:
        lines = []
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("source:"):
                continue
            if stripped == "---":
                continue
            if re.match(r"^\d{4}-\d{2}-\d{2}｜", stripped):
                continue
            lines.append(stripped)
        return re.sub(r"\s+", " ", "\n".join(lines)).strip()
