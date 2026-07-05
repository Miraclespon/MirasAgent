"""Test enhanced memory extraction flow: CoT parsing, evaluator filter, vector dedup."""

import pytest
from unittest.mock import MagicMock

from memory.config import MemoryConfig
from memory.writer import MemoryWriter
from type.memory_types import MemoryType, ExtractedItem


class TestCotParsing:
    """Tests for _parse_cot_output method."""

    def test_parse_cot_output_with_tags(self):
        """Should extract JSON from <output> tags."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config

        raw = '<thinking>some reasoning</thinking>\n<output>[{"type":"user","name":"x","description":"d","body":"b","why":"w"}]</output>'
        result = writer._parse_cot_output(raw)
        assert len(result) == 1
        assert result[0]["name"] == "x"

    def test_parse_cot_output_plain_json(self):
        """Should fall back to plain JSON when no tags present."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config

        raw = '[{"type":"project","name":"p","description":"d","body":"b","why":"w"}]'
        result = writer._parse_cot_output(raw)
        assert len(result) == 1
        assert result[0]["type"] == "project"

    def test_parse_cot_output_markdown_fenced(self):
        """Should strip ``` fences from JSON."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config

        raw = '```\n[{"type":"feedback","name":"f","description":"d","body":"b","why":"w"}]\n```'
        result = writer._parse_cot_output(raw)
        assert len(result) == 1
        assert result[0]["type"] == "feedback"


class TestEvaluatorFilter:
    """Tests for _evaluator_filter method."""

    def test_pass_names_intersection(self):
        """Only items Evaluator explicitly passes are retained."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer._llm_call = MagicMock(return_value=(
            '<output>{"pass": ["proj_tech"], '
            '"reject": [{"name":"bad_one","reason":"why is nonsense"}]}</output>'
        ))
        writer._parse_cot_output = MemoryWriter._parse_cot_output.__get__(
            writer, MemoryWriter
        )

        items = [
            {"type": "project", "name": "proj_tech", "description": "d", "body": "b", "why": "w1"},
            {"type": "user", "name": "bad_one", "description": "d", "body": "b", "why": "user mentioned it"},
        ]
        result = writer._evaluator_filter(items)
        assert len(result) == 1
        assert result[0]["name"] == "proj_tech"

    def test_evaluator_rejects_all(self):
        """When Evaluator rejects everything, return empty list."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer._llm_call = MagicMock(return_value=(
            '<output>{"pass": [], '
            '"reject": [{"name":"x","reason":"bad"}]}</output>'
        ))
        writer._parse_cot_output = MemoryWriter._parse_cot_output.__get__(
            writer, MemoryWriter
        )

        items = [{"type": "user", "name": "x", "description": "d", "body": "b", "why": "w"}]
        result = writer._evaluator_filter(items)
        assert len(result) == 0

    def test_evaluator_llm_error_returns_all(self):
        """On LLM error, all items pass through (fail-open)."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer._llm_call = MagicMock(side_effect=RuntimeError("API error"))
        writer._parse_cot_output = MemoryWriter._parse_cot_output.__get__(
            writer, MemoryWriter
        )

        items = [{"type": "user", "name": "x", "description": "d", "body": "b", "why": "w"}]
        result = writer._evaluator_filter(items)
        assert len(result) == 1


class TestVectorDedup:
    """Tests for _vector_dedup method."""

    def test_duplicate_found(self):
        """Item is blocked when similar memory exists in Chroma."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = ["existing_1"]
        mock_collection.query.return_value.distances = [0.05]  # similarity = 0.95 > 0.85

        writer.collections["user"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.USER, name="test", description="desc",
            body="Backend uses FastAPI", why="tech stack",
        )
        assert writer._vector_dedup(item) is True

    def test_no_duplicate_low_similarity(self):
        """Item passes when no similar memory exists (low similarity)."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = ["existing_1"]
        mock_collection.query.return_value.distances = [0.3]  # similarity = 0.7 < 0.85

        writer.collections["project"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.PROJECT, name="test", description="desc",
            body="Using Redis for caching", why="infra decision",
        )
        assert writer._vector_dedup(item) is False

    def test_empty_collection_returns_false(self):
        """Returns False when the category collection has no entries."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = []
        mock_collection.query.return_value.distances = []

        writer.collections["user"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.USER, name="test", description="desc",
            body="some content", why="reason",
        )
        assert writer._vector_dedup(item) is False

    def test_no_collection_for_type(self):
        """Returns False when no Chroma collection exists for the memory type."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}

        item = ExtractedItem(
            type=MemoryType.REFERENCE, name="test", description="desc",
            body="some url", why="pointer",
        )
        assert writer._vector_dedup(item) is False
