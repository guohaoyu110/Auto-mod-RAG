"""Tests for gold dataset format and validation."""
import tempfile
import json
from pathlib import Path
import pytest

from src.autmod.eval.gold_dataset import (
    GoldDataset, GoldDatasetConfig, 
    GoldEvidence, PositiveExample, NegativeExample,
    ValidationResult
)


# ============ Test Data ============

def create_valid_positive_example():
    """Create a valid positive example."""
    gold_evidence = GoldEvidence(
        doc_id="fj_001",
        location="p15",
        quote="刹车片更换需要扭矩35Nm",
        annotator="张三",
        reviewer="李四"
    )
    return PositiveExample(
        question="FJ40刹车片更换扭矩是多少？",
        category="安装指导",
        gold_evidence=gold_evidence,
        key_facts=["35Nm", "刹车片"],
        source_tags=["人工编写"],
        split="dev"
    )


def create_valid_negative_example():
    """Create a valid negative example."""
    return NegativeExample(
        question="这个零件适配iPhone吗？",
        category="未分类",
        negative_type="irrelevant",
        key_facts=[],
        source_tags=["人工编写"],
        split="test"
    )


# ============ Unit Tests ============

class TestGoldEvidence:
    """Tests for GoldEvidence validation."""
    
    def test_valid_gold_evidence(self):
        """Test valid gold evidence passes validation."""
        evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15",
            quote="刹车片更换需要扭矩35Nm",
            annotator="张三",
            reviewer="李四"
        )
        errors = evidence.validate()
        assert len(errors) == 0
    
    def test_gold_evidence_quote_too_long(self):
        """Test gold evidence with quote > 60 characters."""
        long_quote = "a" * 70
        evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15",
            quote=long_quote,
            annotator="张三",
            reviewer="李四"
        )
        errors = evidence.validate()
        assert len(errors) == 1
        assert "exceeds 60 characters" in errors[0]


class TestPositiveExample:
    """Tests for PositiveExample validation."""
    
    def test_valid_positive_example(self):
        """Test valid positive example passes validation."""
        example = create_valid_positive_example()
        errors = example.validate()
        assert len(errors) == 0
    
    def test_invalid_split(self):
        """Test positive example with invalid split."""
        gold_evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15",
            quote="刹车片更换需要扭矩35Nm",
            annotator="张三",
            reviewer="李四"
        )
        example = PositiveExample(
            question="测试问题",
            category="安装指导",
            gold_evidence=gold_evidence,
            key_facts=["35Nm"],
            source_tags=["人工编写"],
            split="invalid"
        )
        errors = example.validate()
        assert len(errors) == 1
        assert "Invalid split" in errors[0]
    
    def test_long_quote_in_positive_example(self):
        """Test positive example with long quote."""
        long_quote = "a" * 70
        gold_evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15",
            quote=long_quote,
            annotator="张三",
            reviewer="李四"
        )
        example = PositiveExample(
            question="测试问题",
            category="安装指导",
            gold_evidence=gold_evidence,
            key_facts=["35Nm"],
            source_tags=["人工编写"],
            split="dev"
        )
        errors = example.validate()
        assert len(errors) == 1
        assert "exceeds 60 characters" in errors[0]


class TestNegativeExample:
    """Tests for NegativeExample validation."""
    
    def test_valid_negative_example(self):
        """Test valid negative example passes validation."""
        example = create_valid_negative_example()
        errors = example.validate()
        assert len(errors) == 0
    
    def test_invalid_split(self):
        """Test negative example with invalid split."""
        example = NegativeExample(
            question="测试问题",
            category="未分类",
            negative_type="no_evidence",
            key_facts=[],
            source_tags=["人工编写"],
            split="invalid"
        )
        errors = example.validate()
        assert len(errors) == 1
        assert "Invalid split" in errors[0]
    
    def test_invalid_negative_type(self):
        """Test negative example with invalid negative_type."""
        example = NegativeExample(
            question="测试问题",
            category="未分类",
            negative_type="invalid",
            key_facts=[],
            source_tags=["人工编写"],
            split="test"
        )
        errors = example.validate()
        assert len(errors) == 1
        assert "Invalid negative_type" in errors[0]


class TestGoldDatasetLoading:
    """Tests for loading gold dataset from JSONL."""
    
    def test_load_valid_jsonl(self, tmp_path):
        """Test loading valid JSONL file."""
        data = {
            "question": "刹车片更换扭矩是多少？",
            "category": "安装指导",
            "gold_evidence": {
                "doc_id": "fj_001",
                "location": "p15",
                "quote": "刹车片更换需要扭矩35Nm",
                "annotator": "张三",
                "reviewer": "李四"
            },
            "key_facts": ["35Nm", "刹车片"],
            "source_tags": ["人工编写"],
            "split": "dev"
        }
        
        jsonl_path = tmp_path / "questions.jsonl"
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        assert len(dataset.examples) == 1
        assert isinstance(dataset.examples[0], PositiveExample)
    
    def test_load_negative_example(self, tmp_path):
        """Test loading negative example."""
        data = {
            "question": "这个零件适配iPhone吗？",
            "category": "未分类",
            "negative_type": "irrelevant",
            "key_facts": [],
            "source_tags": ["人工编写"],
            "split": "test"
        }
        
        jsonl_path = tmp_path / "questions.jsonl"
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        assert len(dataset.examples) == 1
        assert isinstance(dataset.examples[0], NegativeExample)
    
    def test_load_mixed_examples(self, tmp_path):
        """Test loading mixed positive and negative examples."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Positive example
            json.dump({
                "question": "刹车片更换扭矩？",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p15",
                    "quote": "扭矩35Nm",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": ["35Nm"],
                "source_tags": ["人工编写"],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Negative example
            json.dump({
                "question": "适配iPhone？",
                "category": "未分类",
                "negative_type": "irrelevant",
                "key_facts": [],
                "source_tags": ["人工编写"],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        assert len(dataset.examples) == 2
        assert isinstance(dataset.examples[0], PositiveExample)
        assert isinstance(dataset.examples[1], NegativeExample)
    
    def test_load_invalid_json_line(self, tmp_path):
        """Test loading JSONL with invalid JSON line."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            f.write('{"question": "测试"}\n')  # Valid
            f.write('not valid json\n')  # Invalid
            f.write('{"question": "另一个"}\n')  # Valid
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        # Should still load valid lines
        assert len(dataset.examples) == 2
    
    def test_load_empty_file(self, tmp_path):
        """Test loading empty JSONL file."""
        jsonl_path = tmp_path / "questions.jsonl"
        jsonl_path.write_text("")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        assert len(dataset.examples) == 0


class TestGoldDatasetValidation:
    """Tests for gold dataset validation."""
    
    def test_validate_empty_dataset(self, tmp_path):
        """Test validation of empty dataset."""
        jsonl_path = tmp_path / "questions.jsonl"
        jsonl_path.write_text("")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        assert result.total_questions == 0
        assert result.positive_count == 0
        assert result.negative_count == 0
    
    def test_validate_positive_examples(self, tmp_path):
        """Test validation with positive examples."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Valid positive
            json.dump({
                "question": "问题1",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "35Nm",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": ["35Nm"],
                "source_tags": ["人工"],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Invalid positive (long quote)
            json.dump({
                "question": "问题2",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p2",
                    "quote": "a" * 70,
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": ["35Nm"],
                "source_tags": ["人工"],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        assert result.positive_count == 2
        assert result.split_distribution == {"dev": 1, "test": 1}
        assert len(result.quote_too_long) == 1
    
    def test_validate_negative_examples(self, tmp_path):
        """Test validation with negative examples."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Valid negative
            json.dump({
                "question": "问题1",
                "category": "未分类",
                "negative_type": "no_evidence",
                "key_facts": [],
                "source_tags": ["人工"],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        assert result.negative_count == 1
        assert result.split_distribution == {"test": 1}
    
    def test_validate_category_distribution(self, tmp_path):
        """Test category distribution in validation."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Positive examples in different categories
            for cat in ["安装指导", "车型适配"]:
                json.dump({
                    "question": f"问题-{cat}",
                    "category": cat,
                    "gold_evidence": {
                        "doc_id": "fj_001",
                        "location": "p1",
                        "quote": "内容",
                        "annotator": "张三",
                        "reviewer": "李四"
                    },
                    "key_facts": [],
                    "source_tags": ["人工"],
                    "split": "dev"
                }, f, ensure_ascii=False)
                f.write("\n")
            
            # Negative examples
            for cat in ["安装指导", "未分类"]:
                json.dump({
                    "question": f"负例-{cat}",
                    "category": cat,
                    "negative_type": "no_evidence",
                    "key_facts": [],
                    "source_tags": ["人工"],
                    "split": "test"
                }, f, ensure_ascii=False)
                f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        assert result.category_distribution["安装指导"]["positive"] == 1
        assert result.category_distribution["安装指导"]["negative"] == 1
        assert result.category_distribution["车型适配"]["positive"] == 1
        assert result.category_distribution["未分类"]["negative"] == 1
    
    def test_validate_missing_required_fields(self, tmp_path):
        """Test validation with missing required fields."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Missing gold_evidence fields
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001"
                    # Missing location, quote, annotator, reviewer
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect the issue during parsing or validation


class TestRecommendations:
    """Tests for recommendation generation."""
    
    def test_recommendations_no_negative_examples(self, tmp_path):
        """Test recommendation when no negative examples."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        recommendations = dataset.get_recommendations(result)
        
        assert any("negative examples" in rec.lower() for rec in recommendations)
    
    def test_recommendations_low_positive_count(self, tmp_path):
        """Test recommendation when positive count is low."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for i in range(5):  # Only 5 positive examples
                json.dump({
                    "question": f"问题{i}",
                    "category": "安装指导",
                    "gold_evidence": {
                        "doc_id": "fj_001",
                        "location": f"p{i}",
                        "quote": "内容",
                        "annotator": "张三",
                        "reviewer": "李四"
                    },
                    "key_facts": [],
                    "source_tags": [],
                    "split": "dev"
                }, f, ensure_ascii=False)
                f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        recommendations = dataset.get_recommendations(result)
        
        # Check that recommendation mentions the issue (English version)
        assert any("positive examples" in rec.lower() for rec in recommendations)
    
    def test_recommendations_quote_too_long(self, tmp_path):
        """Test recommendation when quotes are too long."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "a" * 70,
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        recommendations = dataset.get_recommendations(result)
        
        assert any("quote" in rec.lower() or "超过" in rec for rec in recommendations)


class TestReportGeneration:
    """Tests for report generation."""
    
    def test_generate_report(self, tmp_path):
        """Test report generation."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Valid positive
            json.dump({
                "question": "问题1",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Invalid negative (missing required fields)
            json.dump({
                "question": "负例",
                "category": "未分类",
                "negative_type": "invalid",
                "key_facts": [],
                "source_tags": [],
                "split": "invalid"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        report = dataset.generate_report()
        
        assert "GOLD DATASET VALIDATION REPORT" in report
        assert "总题数" in report or "Total questions" in report
        assert "安装指导" in report
        assert "RECOMMENDATIONS" in report or "RECOMMENDATION" in report
    
    def test_generate_report_with_output(self, tmp_path):
        """Test report generation with output file."""
        jsonl_path = tmp_path / "questions.jsonl"
        output_path = tmp_path / "report.md"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        report = dataset.generate_report(output_path)
        
        assert output_path.exists()
        assert output_path.read_text() == report


class TestCrossSegmentQuotes:
    """Tests for cross-segment quote detection."""
    
    def test_cross_segment_range(self):
        """Test detection of cross-segment range locations."""
        evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15-p16",
            quote="内容",
            annotator="张三",
            reviewer="李四"
        )
        assert evidence.is_cross_segment() == True
    
    def test_cross_segment_comma_separated(self):
        """Test detection of comma-separated locations."""
        evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15, p16",
            quote="内容",
            annotator="张三",
            reviewer="李四"
        )
        assert evidence.is_cross_segment() == True
    
    def test_single_segment(self):
        """Test single segment location."""
        evidence = GoldEvidence(
            doc_id="fj_001",
            location="p15",
            quote="内容",
            annotator="张三",
            reviewer="李四"
        )
        assert evidence.is_cross_segment() == False
    
    def test_cross_segment_in_report(self, tmp_path):
        """Test cross-segment detection in validation report."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "跨段问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p15-p16",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        assert len(result.cross_segment_quotes) == 1
        assert result.cross_segment_quotes[0]["location"] == "p15-p16"
        
        report = dataset.generate_report()
        assert "Cross-segment quotes" in report or "跨段引述" in report


class TestMissingFields:
    """Tests for missing field detection."""
    
    def test_missing_annotator(self, tmp_path):
        """Test detection of missing annotator field."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "",  # Missing
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect missing field
        assert len(result.missing_fields) >= 1
        assert any("annotator" in f.get("field", "") for f in result.missing_fields)
    
    def test_missing_reviewer(self, tmp_path):
        """Test detection of missing reviewer field."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": ""  # Missing
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect missing field
        assert len(result.missing_fields) >= 1
        assert any("reviewer" in f.get("field", "") for f in result.missing_fields)
    
    def test_missing_doc_id(self, tmp_path):
        """Test detection of missing doc_id field."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "",  # Missing
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect missing field
        assert len(result.missing_fields) >= 1
        assert any("doc_id" in f.get("field", "") for f in result.missing_fields)
    
    def test_missing_location(self, tmp_path):
        """Test detection of missing location field."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "",  # Missing
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect missing field
        assert len(result.missing_fields) >= 1
        assert any("location" in f.get("field", "") for f in result.missing_fields)
    
    def test_missing_quote(self, tmp_path):
        """Test detection of missing quote field."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "",  # Missing
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should detect missing field
        assert len(result.missing_fields) >= 1
        assert any("quote" in f.get("field", "") for f in result.missing_fields)
    
    def test_missing_fields_in_report(self, tmp_path):
        """Test missing fields in validation report."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            json.dump({
                "question": "问题",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p1",
                    "quote": "内容",
                    "annotator": "",  # Missing
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        report = dataset.generate_report()
        
        assert "Missing required fields" in report or "缺失字段" in report
