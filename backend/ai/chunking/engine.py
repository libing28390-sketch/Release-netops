"""Deterministic, structure-aware chunking for network operations knowledge."""
from __future__ import annotations
import hashlib, json, math, re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+(?:[-./][A-Za-z0-9_]+)*")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?；;.!?])\s+|\n{2,}")
_LIST_PREFIX_RE = re.compile(r"^(?:\d+[.)]|[-*])\s+")
_CLI_CMD_RE = re.compile(r"^(?:display|show|system-view|interface|router|ospf|bgp|vlan|undo|no|ip|ipv6)\b", re.I)
_CLI_LANGUAGES = {"bash", "cisco", "cli", "cmd", "command", "h3c", "huawei", "junos", "network", "shell", "textfsm"}
_OUTPUT_LANGUAGES = {"output", "console", "terminal", "textfsm-output"}
_WARNING_MARKERS = ("warning", "caution", "注意", "警告", "风险")
_NOTE_MARKERS = ("note", "tip", "说明", "提示")
_PREREQUISITE_MARKERS = ("prerequisite", "prerequisites", "before you begin", "requirements", "requirement", "前提", "前置条件", "准备工作")
_EXAMPLE_MARKERS = ("example", "examples", "sample", "示例", "样例", "案例")
_ALLOWED_STRUCTURE_TYPES = frozenset({"heading", "paragraph", "cli", "output", "table", "warning", "prerequisite", "example", "code", "list"})
_ALLOWED_CHUNK_ROLES = frozenset({"standalone", "parent", "child", "heading"})
_TROUBLESHOOTING_MARKERS = ("troubleshoot", "故障", "排障", "排查", "现象", "原因", "解决方案", "symptom", "cause", "solution", "symptoms", "causes", "resolution", "症状", "处理")
_CONFIG_MARKERS = ("配置", "configuration", "configure", "部署", "开通", "启用", "setup")
_VERIFICATION_MARKERS = ("验证", "检查", "查看", "verify", "verification", "check", "show", "display")
_COMMAND_MARKERS = ("命令", "command", "参数", "syntax", "语法", "视图", "view")
_PARENT_TYPES = frozenset({"command_reference", "configuration", "procedure", "troubleshooting", "table"})
_CLI_PREFIXES = ("display ", "show ", "system-view", "configure terminal", "interface ", "router ", "ospf ", "bgp ", "vlan ", "undo ", "no ")
_STRUCTURE_MAP = {"cli_command": "cli", "cli_configuration": "cli", "command_output": "output", "note": "paragraph", "procedure_step": "list"}
_EMBED_META_FIELDS = ("document_category", "product_family", "product_series", "product_model", "os_family", "os_generation", "software_train", "software_release", "cli_platform", "feature_domain", "feature", "subfeature", "risk_level", "verification_level", "rag_priority")
_DEFAULT_TARGET_TOKENS = {"command": 220, "command_reference": 300, "concept": 600, "configuration": 360, "procedure": 360, "verification": 240, "troubleshooting": 450, "command_output": 450, "table": 450, "warning": 180, "faq": 300, "code": 350}
_DEFAULT_MAX_TOKENS = {"command": 500, "command_reference": 500, "concept": 1000, "configuration": 1800, "procedure": 1500, "verification": 600, "troubleshooting": 1800, "command_output": 900, "table": 1000, "warning": 400, "faq": 800, "code": 900}

def _clean_text(value: str) -> str:
    return "\n".join(line.rstrip() for line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()

def _normalised_hash(value: str) -> str:
    return hashlib.sha256("\n".join(line.strip() for line in _clean_text(value).splitlines()).encode("utf-8")).hexdigest()

def estimate_token_count(text: str) -> int:
    value = _clean_text(text)
    if not value:
        return 0
    cjk = len(_CJK_RE.findall(value))
    latin = sum(max(1, math.ceil(len(m.group(0)) / 4)) for m in _LATIN_TOKEN_RE.finditer(value))
    punct = sum(1 for c in value if not c.isspace() and not _CJK_RE.match(c) and not c.isalnum() and c != "_")
    return max(1, cjk + latin + math.ceil(punct / 4))

@dataclass(frozen=True)
class ChunkingConfig:
    target_tokens: Mapping[str, int] = field(default_factory=lambda: dict(_DEFAULT_TARGET_TOKENS))
    max_tokens: Mapping[str, int] = field(default_factory=lambda: dict(_DEFAULT_MAX_TOKENS))
    min_tokens: int = 100
    overlap_ratio: float = 0.10
    parent_min_blocks: int = 2

    def __post_init__(self) -> None:
        if self.min_tokens <= 0:
            raise ValueError("min_tokens must be positive")
        if not 0 <= self.overlap_ratio < 0.5:
            raise ValueError("overlap_ratio must be in [0, 0.5)")
        if self.parent_min_blocks < 2:
            raise ValueError("parent_min_blocks must be at least 2")
        for name, val in self.target_tokens.items():
            if val <= 0:
                raise ValueError(f"target_tokens[{name}] must be positive")
        for name, val in self.max_tokens.items():
            if val <= 0:
                raise ValueError(f"max_tokens[{name}] must be positive")
            if val < self.target_tokens.get(name, val):
                raise ValueError(f"max_tokens[{name}] cannot be below target_tokens")

    def as_dict(self) -> dict[str, Any]:
        return {"target_tokens": dict(sorted(self.target_tokens.items())), "max_tokens": dict(sorted(self.max_tokens.items())), "min_tokens": self.min_tokens, "overlap_ratio": self.overlap_ratio, "parent_min_blocks": self.parent_min_blocks}

    def configuration_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()

    def target(self, chunk_type: str) -> int:
        return int(self.target_tokens.get(chunk_type, self.target_tokens.get("concept", 600)))

    def maximum(self, chunk_type: str) -> int:
        return int(self.max_tokens.get(chunk_type, self.max_tokens.get("concept", 1000)))

@dataclass
class _Block:
    block_type: str
    text: str
    heading_path: tuple[str, ...]
    start_line: int
    end_line: int
    language: str = ""
    atomic: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return estimate_token_count(self.text)

@dataclass
class Chunk:
    chunk_id: str
    chunk_role: str
    chunk_type: str
    raw_content: str
    embedding_content: str
    heading_path: tuple[str, ...]
    token_count: int
    content_hash: str
    ordinal: int
    structure_types: tuple[str, ...] = ()
    neighbor_chunk_ids: tuple[str, ...] = ()
    page: int | None = None
    parser_version: str = ""
    document_version: str = ""
    index_version: str = ""
    size_class: str = "normal"
    parent_chunk_id: str | None = None
    source_locator: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    is_retrieval_candidate: bool = True
    oversize_reason: str | None = None

    @property
    def content(self) -> str:
        return self.raw_content

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.chunk_id, "chunk_id": self.chunk_id, "chunk_role": self.chunk_role, "chunk_type": self.chunk_type,
            "structure_types": list(self.structure_types), "neighbor_chunk_ids": list(self.neighbor_chunk_ids),
            "content": self.raw_content, "raw_content": self.raw_content, "embedding_content": self.embedding_content,
            "heading_path": list(self.heading_path), "token_count": self.token_count, "content_hash": self.content_hash,
            "ordinal": self.ordinal, "parent_chunk_id": self.parent_chunk_id, "source_locator": dict(self.source_locator),
            "page": self.page, "parser_version": self.parser_version, "document_version": self.document_version,
            "index_version": self.index_version, "size_class": self.size_class, "metadata": dict(self.metadata),
            "is_retrieval_candidate": self.is_retrieval_candidate, "oversize_reason": self.oversize_reason,
            "section": " > ".join(self.heading_path) if self.heading_path else "General Overview",
        }

class ChunkingValidationError(ValueError):
    """Raised when a generated chunk set violates V2 invariants."""

class ChunkingEngine:
    chunker_version = "network-structure-v2"
    parser_version = "markdown-network-parser-v2"
    default_index_version = "index-pending"

    def __init__(self, config: ChunkingConfig | None = None, token_counter: Callable[[str], int] | None = None) -> None:
        self.config = config or ChunkingConfig()
        self._token_counter = token_counter or estimate_token_count

    def chunk(self, markdown_text: str, *, document_identity: str = "document", document_metadata: Mapping[str, Any] | None = None, target_tokens_override: int | None = None) -> list[Chunk]:
        blocks = self._parse_blocks(markdown_text)
        if not blocks:
            return []
        groups: list[list[_Block]] = []
        current_key: tuple[str, ...] | None = None
        for block in blocks:
            key = self._parent_path(block.heading_path)
            if not groups or key != current_key:
                groups.append([])
                current_key = key
            groups[-1].append(block)
        result: list[Chunk] = []
        ordinal = 0

        def emit(role: str, chunk_type: str, grp: Sequence[_Block], parent_id: str | None = None, **kw: Any) -> Chunk:
            nonlocal ordinal
            chk = self._make_chunk(role=role, chunk_type=chunk_type, blocks=grp, parent_chunk_id=parent_id, ordinal=ordinal, document_identity=document_identity, document_metadata=document_metadata, target_tokens_override=target_tokens_override, **kw)
            ordinal += 1
            return chk

        for group in groups:
            chunk_type = self._infer_chunk_type(group)
            parent_path = self._parent_path(group[0].heading_path)
            group_tokens = self._token_counter(self._render_blocks(group, parent_path))
            maximum = self.config.maximum(chunk_type)
            if not self._needs_parent_child(group, chunk_type, group_tokens, maximum):
                result.append(emit("standalone", chunk_type, group))
                continue
            oversize = "parent_context" if group_tokens > maximum else None
            parent = emit("parent", chunk_type, group, force_retrieval_candidate=False, oversize_reason=oversize)
            packs = self._pack_blocks(self._split_oversized_blocks(group, chunk_type), chunk_type, target_tokens_override)
            if len(packs) == 1 and _normalised_hash(self._render_blocks(packs[0], parent_path)) == parent.content_hash:
                ordinal -= 1
                result.append(emit("standalone", chunk_type, group, oversize_reason=parent.oversize_reason))
                continue
            result.append(parent)
            result.extend(emit("child", chunk_type, pack, parent_id=parent.chunk_id) for pack in packs)
        result = self._deduplicate_exact(result)
        self._link_neighbors(result)
        self.validate(result)
        return result

    @staticmethod
    def _deduplicate_exact(chunks: Sequence[Chunk]) -> list[Chunk]:
        by_hash: dict[str, list[Chunk]] = {}
        for c in chunks:
            by_hash.setdefault(c.content_hash, []).append(c)
        replacement: dict[str, str] = {}
        retained_ids: set[str] = set()
        for items in by_hash.values():
            keeper = items[0] if len(items) == 1 else (next((i for i in items if i.chunk_role == "parent"), None) or next((i for i in items if i.is_retrieval_candidate), items[0]))
            retained_ids.add(keeper.chunk_id)
            for item in items:
                if item.chunk_id != keeper.chunk_id:
                    replacement[item.chunk_id] = keeper.chunk_id
        retained = [c for c in chunks if c.chunk_id in retained_ids]
        for c in retained:
            if c.parent_chunk_id in replacement:
                c.parent_chunk_id = replacement[c.parent_chunk_id]
            c.ordinal = sum(1 for item in retained if item.ordinal < c.ordinal)
        return retained

    @staticmethod
    def _link_neighbors(chunks: Sequence[Chunk]) -> None:
        cands = [c for c in chunks if c.is_retrieval_candidate]
        for i, c in enumerate(cands):
            c.neighbor_chunk_ids = tuple(cands[j].chunk_id for j in (i - 1, i + 1) if 0 <= j < len(cands))

    def validate(self, chunks: Sequence[Chunk]) -> None:
        by_id = {c.chunk_id: c for c in chunks}
        if len(by_id) != len(chunks):
            raise ChunkingValidationError("chunk ids must be unique")
        hashes: set[str] = set()
        for c in chunks:
            stripped = c.raw_content.strip()
            checks = (
                (c.chunk_role not in _ALLOWED_CHUNK_ROLES, f"unsupported chunk role: {c.chunk_role}"),
                (not stripped, "empty chunk content"),
                (bool(_HEADING_RE.fullmatch(stripped)), "heading-only chunk is not allowed"),
                (c.token_count <= 0, "chunk token_count must be positive"),
                (c.content_hash in hashes, "duplicate chunk content hash"),
                (any(s not in _ALLOWED_STRUCTURE_TYPES for s in c.structure_types), "unsupported structure type"),
                (c.size_class not in {"normal", "undersized", "oversized"}, "unsupported chunk size class"),
                (c.token_count > self.config.maximum(c.chunk_type) and not c.oversize_reason, "oversized chunk must include a reason"),
                (c.chunk_role == "child" and c.parent_chunk_id not in by_id, "child chunk has no parent"),
                (c.chunk_role == "child" and c.parent_chunk_id == c.chunk_id, "chunk cannot be its own parent"),
                (any(n == c.chunk_id for n in c.neighbor_chunk_ids), "chunk cannot be its own neighbour"),
                (any(n not in by_id for n in c.neighbor_chunk_ids), "neighbour chunk does not exist"),
                (c.raw_content.count("```") % 2 != 0 or c.raw_content.count("~~~") % 2 != 0, "unclosed code fence"),
            )
            for failed, msg in checks:
                if failed:
                    raise ChunkingValidationError(msg)
            hashes.add(c.content_hash)
        for c in chunks:
            if any(c.chunk_id not in by_id[n].neighbor_chunk_ids for n in c.neighbor_chunk_ids):
                raise ChunkingValidationError("neighbour relation must be symmetric")

    def _parse_blocks(self, markdown_text: str) -> list[_Block]:
        lines = _clean_text(markdown_text).splitlines()
        blocks: list[_Block] = []
        heading_stack: list[tuple[int, str]] = []
        buf: list[str] = []
        buf_start, in_fence, fence_char, fence_len, fence_lang, fence_start = 1, False, "", 0, "", 0
        path = lambda: tuple(t for _, t in heading_stack)

        def flush(end_line: int) -> None:
            nonlocal buf
            text = _clean_text("\n".join(buf))
            if text:
                blocks.append(self._classify_text_block(text, path(), buf_start, end_line))
            buf = []

        i = 0
        while i < len(lines):
            line, ln = lines[i], i + 1
            fm = _FENCE_RE.match(line)
            if in_fence:
                buf.append(line)
                if fm and fm.group(1)[0] == fence_char and len(fm.group(1)) >= fence_len:
                    in_fence = False
                    blocks.append(self._classify_code_block(_clean_text("\n".join(buf)), path(), fence_start, ln, fence_lang))
                    buf = []
                i += 1
                continue
            if fm:
                flush(ln - 1)
                in_fence, fence_char, fence_len, fence_start = True, fm.group(1)[0], len(fm.group(1)), ln
                fence_lang = fm.group(2).strip().split()[0].lower() if fm.group(2).strip() else ""
                buf = [line]
                i += 1
                continue
            hm = _HEADING_RE.match(line)
            if hm:
                flush(ln - 1)
                lvl = len(hm.group(1))
                heading_stack = [item for item in heading_stack if item[0] < lvl]
                heading_stack.append((lvl, hm.group(2).strip().strip("#").strip()))
                i += 1
                continue
            if self._is_table_start(lines, i):
                flush(ln - 1)
                t_start, t_lines = ln, [line]
                i += 1
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    t_lines.append(lines[i])
                    i += 1
                blocks.append(_Block("table", _clean_text("\n".join(t_lines)), path(), t_start, i, atomic=True))
                continue
            if not line.strip():
                flush(ln - 1)
            else:
                if not buf:
                    buf_start = ln
                buf.append(line)
            i += 1
        if in_fence:
            blocks.append(self._classify_code_block(_clean_text("\n".join(buf)), path(), fence_start, len(lines), fence_lang))
        else:
            flush(len(lines))
        return blocks

    @staticmethod
    def _is_table_start(lines: Sequence[str], index: int) -> bool:
        return index + 1 < len(lines) and "|" in lines[index].strip() and bool(_TABLE_SEPARATOR_RE.match(lines[index + 1].strip()))

    def _classify_text_block(self, text: str, path: tuple[str, ...], start: int, end: int) -> _Block:
        lowered = f"{' '.join(path)} {text}".lower()
        first = text.splitlines()[0].strip().lower() if text.splitlines() else ""
        head = f"{path[-1].lower() if path else ''} {first}"
        has_warn = any(m in head for m in _WARNING_MARKERS)
        if (first.startswith(">") and has_warn) or (has_warn and len(text) <= 1200):
            return _Block("warning", text, path, start, end, atomic=True)
        if any(m in head for m in _NOTE_MARKERS) and len(text) <= 1200:
            return _Block("note", text, path, start, end, atomic=True)
        if any(m in lowered for m in _PREREQUISITE_MARKERS):
            return _Block("prerequisite", text, path, start, end, atomic=True)
        if any(m in lowered for m in _EXAMPLE_MARKERS):
            return _Block("example", text, path, start, end, atomic=True)
        if _LIST_PREFIX_RE.match(text):
            kind = "procedure_step" if any(m in lowered for m in _CONFIG_MARKERS + ("步骤", "step", "procedure")) else "list"
            return _Block(kind, text, path, start, end, atomic=True)
        return _Block("paragraph", text, path, start, end)

    def _classify_code_block(self, text: str, path: tuple[str, ...], start: int, end: int, language: str) -> _Block:
        lowered = f"{' '.join(path)} {text}".lower()
        lines = [l.strip() for l in text.splitlines() if l.strip() and not _FENCE_RE.match(l)]
        if language in _OUTPUT_LANGUAGES or any(l.startswith(("<", "[", "Neighbor", "State:", "OSPF Process")) for l in lines):
            kind = "command_output"
        elif language in _CLI_LANGUAGES or self._looks_like_cli(lines, lowered):
            kind = "cli_configuration" if len(lines) > 1 else "cli_command"
        else:
            kind = "code"
        return _Block(kind, text, path, start, end, language=language, atomic=True, metadata={"atomic_unit": True})

    @staticmethod
    def _looks_like_cli(lines: Sequence[str], lowered: str) -> bool:
        return bool(lines) and (any(l.lower().startswith(_CLI_PREFIXES) for l in lines) or "命令" in lowered)

    @staticmethod
    def _parent_path(path: tuple[str, ...]) -> tuple[str, ...]:
        return path[:2] if path else ("General Overview",)

    def _infer_chunk_type(self, blocks: Sequence[_Block]) -> str:
        lowered = f"{' '.join(' '.join(b.heading_path) for b in blocks)} {' '.join(b.text for b in blocks)}".lower()
        kinds = {b.block_type for b in blocks}
        if "table" in kinds:
            return "table"
        if "command_output" in kinds:
            return "command_output"
        if "warning" in kinds or "note" in kinds:
            return "warning"
        if "cli_command" in kinds and len(blocks) == 1:
            return "command"
        if any(m in lowered for m in _TROUBLESHOOTING_MARKERS):
            return "troubleshooting"
        if "cli_configuration" in kinds:
            return "configuration"
        if any(m in lowered for m in _VERIFICATION_MARKERS) and not any(m in lowered for m in _CONFIG_MARKERS):
            return "verification"
        if any(m in lowered for m in _COMMAND_MARKERS):
            return "command_reference"
        if any(m in lowered for m in _CONFIG_MARKERS):
            return "configuration"
        return "concept"

    def _needs_parent_child(self, blocks: Sequence[_Block], chunk_type: str, tokens: int, maximum: int) -> bool:
        return tokens > maximum or (chunk_type in _PARENT_TYPES and len(blocks) >= self.config.parent_min_blocks)

    @staticmethod
    def _unwrap_fence(text: str) -> tuple[list[str], list[str], list[str]]:
        lines = text.splitlines()
        op = [lines[0]] if lines and _FENCE_RE.match(lines[0]) else []
        cl = [lines[-1]] if len(lines) > 1 and _FENCE_RE.match(lines[-1]) else []
        return op, cl, (lines[1:-1] if op and cl else lines)

    def _split_oversized_blocks(self, blocks: Sequence[_Block], chunk_type: str) -> list[_Block]:
        result: list[_Block] = []
        maximum = self.config.maximum(chunk_type)
        for b in blocks:
            if b.tokens <= maximum:
                result.append(b)
            elif b.block_type == "table":
                result.extend(self._split_table_block(b, maximum))
            elif b.block_type in {"cli_command", "cli_configuration"}:
                result.extend(self._split_cli_block(b, maximum))
            elif b.block_type == "command_output":
                result.append(_Block(b.block_type, b.text, b.heading_path, b.start_line, b.end_line, language=b.language, atomic=True, metadata={"oversize_reason": "atomic_output"}))
            elif b.block_type == "code":
                result.extend(self._split_line_block(b, maximum))
            else:
                result.extend(self._split_sentence_block(b, maximum))
        return result

    def _split_cli_block(self, block: _Block, maximum: int) -> list[_Block]:
        op, cl, body = self._unwrap_fence(block.text)
        groups: list[list[str]] = []
        for raw in body:
            line = raw.rstrip()
            stripped = line.strip()
            starts = bool(stripped and not line.startswith((" ", "\t")) and not stripped.startswith(("|", "#", "!")))
            if not groups or (starts and groups[-1]):
                groups.append([])
            groups[-1].append(line)
        if not groups:
            return [block]
        result: list[_Block] = []
        cur: list[str] = []
        start = block.start_line
        for grp in groups:
            if cur and self._token_counter("\n".join(op + cur + grp + cl)) > maximum:
                result.append(_Block(block.block_type, _clean_text("\n".join(op + cur + cl)), block.heading_path, start, start + len(cur) - 1, language=block.language, atomic=True, metadata={"atomic_unit": True, "oversize_reason": "command_boundary"}))
                start += len(cur)
                cur = []
            cur.extend(grp)
        if cur:
            packed = "\n".join(op + cur + cl)
            reason = "atomic_command" if self._token_counter(packed) > maximum else "command_boundary"
            result.append(_Block(block.block_type, _clean_text(packed), block.heading_path, start, block.end_line, language=block.language, atomic=True, metadata={"atomic_unit": True, "oversize_reason": reason}))
        return result

    def _split_table_block(self, block: _Block, maximum: int) -> list[_Block]:
        lines = block.text.splitlines()
        if len(lines) <= 2:
            return self._split_line_block(block, maximum)
        header, result, cur, start = lines[:2], [], list(lines[:2]), block.start_line
        for line in lines[2:]:
            if len(cur) > 2 and self._token_counter("\n".join(cur + [line])) > maximum:
                result.append(_Block("table", _clean_text("\n".join(cur)), block.heading_path, start, start + len(cur) - 1, atomic=True))
                start += len(cur) - 2
                cur = list(header)
            cur.append(line)
        if len(cur) > 2:
            result.append(_Block("table", _clean_text("\n".join(cur)), block.heading_path, start, block.end_line, atomic=True))
        return result or [block]

    def _split_line_block(self, block: _Block, maximum: int) -> list[_Block]:
        op, cl, body = self._unwrap_fence(block.text)
        result: list[_Block] = []
        cur: list[str] = []
        start = block.start_line
        for line in body:
            if cur and self._token_counter("\n".join(op + cur + [line] + cl)) > maximum:
                result.append(_Block(block.block_type, _clean_text("\n".join(op + cur + cl)), block.heading_path, start, start + len(cur) - 1, language=block.language, atomic=False, metadata={"oversize_reason": "line_boundary"}))
                start += len(cur)
                cur = []
            cur.append(line)
        if cur:
            result.append(_Block(block.block_type, _clean_text("\n".join(op + cur + cl)), block.heading_path, start, block.end_line, language=block.language, atomic=False, metadata={"oversize_reason": "line_boundary"}))
        return result

    def _split_sentence_block(self, block: _Block, maximum: int) -> list[_Block]:
        sents = [p.strip() for p in _SENTENCE_RE.split(block.text) if p.strip()]
        if len(sents) <= 1:
            return self._split_line_block(block, maximum)
        result: list[_Block] = []
        cur: list[str] = []
        for s in sents:
            if cur and self._token_counter(" ".join(cur + [s])) > maximum:
                result.append(_Block("paragraph", " ".join(cur), block.heading_path, block.start_line, block.end_line, atomic=False, metadata={"oversize_reason": "sentence_boundary"}))
                cur = [cur[-1]] if self.config.overlap_ratio > 0 and len(cur) > 1 else []
            cur.append(s)
        if cur:
            result.append(_Block("paragraph", " ".join(cur), block.heading_path, block.start_line, block.end_line, atomic=False, metadata={"oversize_reason": "sentence_boundary"}))
        return result

    def _pack_blocks(self, blocks: Sequence[_Block], chunk_type: str, target_override: int | None) -> list[list[_Block]]:
        target, maximum = int(target_override or self.config.target(chunk_type)), self.config.maximum(chunk_type)
        if target <= 0:
            raise ValueError("target_tokens_override must be positive")
        target = min(target, maximum)
        packs: list[list[_Block]] = []
        cur: list[_Block] = []
        parent_semantic = chunk_type in _PARENT_TYPES
        for b in blocks:
            cand = self._token_counter(self._render_blocks([*cur, b], b.heading_path))
            if cur and (cand > maximum or cand > target or (parent_semantic and b.heading_path != cur[-1].heading_path)):
                packs.append(cur)
                cur = []
            cur.append(b)
        if cur:
            packs.append(cur)
        return packs

    def _render_blocks(self, blocks: Sequence[_Block], heading_path: Sequence[str]) -> str:
        prefix = " > ".join(item for item in heading_path if item)
        parts = [prefix] if prefix else []
        for b in blocks:
            local = b.heading_path[len(heading_path):] if len(b.heading_path) > len(heading_path) else ()
            if local:
                parts.append(" > ".join(local))
            parts.append(b.text)
        return _clean_text("\n\n".join(parts))

    def _make_chunk(self, *, role: str, chunk_type: str, blocks: Sequence[_Block], parent_chunk_id: str | None, ordinal: int, document_identity: str, document_metadata: Mapping[str, Any] | None, target_tokens_override: int | None, force_retrieval_candidate: bool | None = None, oversize_reason: str | None = None) -> Chunk:
        heading_path = self._parent_path(blocks[0].heading_path)
        raw_content = self._render_blocks(blocks, heading_path)
        token_count = self._token_counter(raw_content)
        content_hash = _normalised_hash(raw_content)
        identity = "|".join([str(document_identity), role, chunk_type, parent_chunk_id or "", ",".join(heading_path), str(blocks[0].start_line), str(blocks[-1].end_line), content_hash])
        chunk_id = f"chk_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:24]}"
        metadata = dict(document_metadata or {})
        structure_types = self._structure_types(blocks, heading_path)
        parser_version = str(metadata.get("parser_version") or self.parser_version)
        document_version = str(metadata.get("document_version") or metadata.get("source_version") or "unversioned")
        index_version = str(metadata.get("index_version") or self.default_index_version)
        resolved_oversize = oversize_reason or next((b.metadata.get("oversize_reason") for b in blocks if b.metadata.get("oversize_reason")), None)
        size_class = "undersized" if token_count < self.config.min_tokens else ("oversized" if token_count > self.config.maximum(chunk_type) else "normal")
        if size_class == "oversized" and not resolved_oversize:
            resolved_oversize = "token_budget"
        metadata.update({
            "chunk_role": role, "chunk_type": chunk_type, "heading_path": list(heading_path),
            "structure_types": list(structure_types), "chunker_version": self.chunker_version,
            "parser_version": parser_version, "document_version": document_version, "index_version": index_version,
            "size_class": size_class, "config_hash": self.config.configuration_hash(),
            "language": blocks[0].language or metadata.get("language", "zh-CN"), "commands": self._extract_commands(blocks),
        })
        source_locator: dict[str, Any] = {"line_start": min(b.start_line for b in blocks), "line_end": max(b.end_line for b in blocks)}
        raw_page = next((b.metadata.get("page") for b in blocks if b.metadata.get("page") is not None), metadata.get("page"))
        if raw_page is not None:
            try:
                source_locator["page"] = int(raw_page)
            except (TypeError, ValueError):
                pass
        retrieval_candidate = False if role == "parent" else (force_retrieval_candidate if force_retrieval_candidate is not None else True)
        return Chunk(
            chunk_id=chunk_id, chunk_role=role, chunk_type=chunk_type, raw_content=raw_content,
            embedding_content=self._build_embedding_content(raw_content, heading_path, chunk_type, metadata),
            heading_path=heading_path, token_count=token_count, content_hash=content_hash, ordinal=ordinal,
            structure_types=structure_types, page=source_locator.get("page"), parser_version=parser_version,
            document_version=document_version, index_version=index_version, size_class=size_class,
            parent_chunk_id=parent_chunk_id, source_locator=source_locator, metadata=metadata,
            is_retrieval_candidate=retrieval_candidate, oversize_reason=resolved_oversize,
        )

    @staticmethod
    def _structure_types(blocks: Sequence[_Block], heading_path: Sequence[str]) -> tuple[str, ...]:
        vals: set[str] = {"heading"} if heading_path else set()
        pt = " ".join(heading_path).lower()
        if any(m in pt for m in _EXAMPLE_MARKERS):
            vals.add("example")
        if any(m in pt for m in _PREREQUISITE_MARKERS):
            vals.add("prerequisite")
        for b in blocks:
            k = b.block_type
            if k in _STRUCTURE_MAP:
                vals.add(_STRUCTURE_MAP[k])
            elif k in _ALLOWED_STRUCTURE_TYPES:
                vals.add(k)
            elif k:
                vals.add("paragraph")
        return tuple(sorted(vals))

    @staticmethod
    def _extract_commands(blocks: Sequence[_Block]) -> list[str]:
        cmds: list[str] = []
        for b in blocks:
            if b.block_type not in {"cli_command", "cli_configuration", "command_output"}:
                continue
            for line in b.text.splitlines():
                s = line.strip().strip("`")
                if s and not s.startswith(("<", "#", "```")) and _CLI_CMD_RE.match(s) and s not in cmds:
                    cmds.append(s)
        return cmds[:20]

    @staticmethod
    def _build_embedding_content(raw_content: str, heading_path: Sequence[str], chunk_type: str, metadata: Mapping[str, Any]) -> str:
        lines = [
            f"vendor: {metadata.get('vendor', 'all')}",
            f"platform: {metadata.get('platform') or 'platform-neutral'}",
            f"version: {metadata.get('verified_version') or metadata.get('version') or 'unspecified'}",
            f"type: {chunk_type}",
            f"path: {' > '.join(heading_path) if heading_path else 'General Overview'}",
            *(f"{f}: {metadata[f]}" for f in _EMBED_META_FIELDS if metadata.get(f) not in (None, "", [], {})),
        ]
        if metadata.get("commands"):
            lines.append(f"commands: {'; '.join(metadata['commands'])}")
        lines.append(raw_content)
        return "\n".join(lines)
