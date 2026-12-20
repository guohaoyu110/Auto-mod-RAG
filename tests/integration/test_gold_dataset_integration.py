"""Integration tests for gold dataset validation."""
import tempfile
import json
from pathlib import Path
import pytest

from src.autmod.eval.gold_dataset import GoldDataset, GoldDatasetConfig


class TestGoldDatasetIntegration:
    """Integration tests for gold dataset validation."""
    
    def test_full_validation_workflow(self, tmp_path):
        """Test full validation workflow from loading to report generation."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        # Create a realistic dataset with various scenarios
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Positive example - dev set
            json.dump({
                "question": "FJ40刹车片更换扭矩是多少？",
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
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Positive example - test set
            json.dump({
                "question": "FJ60制动液更换周期？",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_002",
                    "location": "p22",
                    "quote": "制动液每2年更换",
                    "annotator": "王五",
                    "reviewer": "赵六"
                },
                "key_facts": ["2年", "制动液"],
                "source_tags": ["人工编写"],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Negative example - no evidence
            json.dump({
                "question": "这个零件适配FJ62吗？",
                "category": "车型适配",
                "negative_type": "no_evidence",
                "key_facts": [],
                "source_tags": ["人工编写"],
                "split": "dev"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Negative example - irrelevant
            json.dump({
                "question": "这个零件适配iPhone吗？",
                "category": "未分类",
                "negative_type": "irrelevant",
                "key_facts": [],
                "source_tags": ["人工编写"],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        # Load dataset
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        assert len(dataset.examples) == 4
        
        # Validate
        result = dataset.validate()
        
        # Check summary
        assert result.total_questions == 4
        assert result.positive_count == 2
        assert result.negative_count == 2
        
        # Check split distribution
        assert result.split_distribution == {"dev": 2, "test": 2}
        
        # Check category distribution
        assert "安装指导" in result.category_distribution
        assert "车型适配" in result.category_distribution
        assert "未分类" in result.category_distribution
        
        # Check recommendations
        recommendations = dataset.get_recommendations(result)
        assert len(recommendations) > 0
    
    def test_validation_with_errors(self, tmp_path):
        """Test validation with various error scenarios."""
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
            
            # Invalid split
            json.dump({
                "question": "问题2",
                "category": "安装指导",
                "gold_evidence": {
                    "doc_id": "fj_001",
                    "location": "p2",
                    "quote": "内容",
                    "annotator": "张三",
                    "reviewer": "李四"
                },
                "key_facts": [],
                "source_tags": [],
                "split": "invalid_split"
            }, f, ensure_ascii=False)
            f.write("\n")
            
            # Negative with invalid type
            json.dump({
                "question": "负例1",
                "category": "未分类",
                "negative_type": "invalid_type",
                "key_facts": [],
                "source_tags": [],
                "split": "test"
            }, f, ensure_ascii=False)
            f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Should have errors
        assert len(result.errors) > 0
        
        # Check error message content
        error_str = " ".join(result.errors)
        assert "invalid_split" in error_str.lower() or "Invalid split" in error_str
    
    def test_category_statistics(self, tmp_path):
        """Test category distribution statistics."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        with open(jsonl_path, "w", encoding="utf-8") as f:
            # Multiple examples per category
            categories = ["安装指导", "车型适配", "SKU查询", "报价规则", "故障排查"]
            
            for cat in categories:
                # Positive example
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
                    "source_tags": [],
                    "split": "dev"
                }, f, ensure_ascii=False)
                f.write("\n")
                
                # Negative example
                json.dump({
                    "question": f"负例-{cat}",
                    "category": cat,
                    "negative_type": "no_evidence",
                    "key_facts": [],
                    "source_tags": [],
                    "split": "test"
                }, f, ensure_ascii=False)
                f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Check category distribution
        for cat in categories:
            assert cat in result.category_distribution
            assert result.category_distribution[cat]["positive"] == 1
            assert result.category_distribution[cat]["negative"] == 1
    
    def test_large_dataset_performance(self, tmp_path):
        """Test validation performance with larger dataset."""
        jsonl_path = tmp_path / "questions.jsonl"
        
        # Create 50 examples (25 positive, 25 negative)
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for i in range(25):
                # Positive example
                json.dump({
                    "question": f"问题{i}",
                    "category": "安装指导",
                    "gold_evidence": {
                        "doc_id": "fj_001",
                        "location": f"p{i}",
                        "quote": f"内容{i}",
                        "annotator": "张三",
                        "reviewer": "李四"
                    },
                    "key_facts": [],
                    "source_tags": [],
                    "split": "dev" if i < 15 else "test"
                }, f, ensure_ascii=False)
                f.write("\n")
                
                # Negative example
                json.dump({
                    "question": f"负例{i}",
                    "category": "安装指导",
                    "negative_type": "no_evidence",
                    "key_facts": [],
                    "source_tags": [],
                    "split": "test" if i < 15 else "dev"
                }, f, ensure_ascii=False)
                f.write("\n")
        
        dataset = GoldDataset.load_from_jsonl(jsonl_path)
        result = dataset.validate()
        
        # Check counts
        assert result.positive_count == 25
        assert result.negative_count == 25


class TestValidationReport:
    """Tests for validation report format."""
    
    def test_report_contains_required_sections(self, tmp_path):
        """Test report contains all required sections."""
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
        report = dataset.generate_report()
        
        # Check required sections
        assert "GOLD DATASET VALIDATION REPORT" in report
        assert "SUMMARY" in report
        assert "DISTRIBUTION" in report
        assert "RECOMMENDATIONS" in report
    
    def test_report_json_serializable(self, tmp_path):
        """Test that validation result is JSON serializable."""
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
        
        # Should be JSON serializable
        result_dict = result.to_dict()
        assert isinstance(result_dict, dict)
        assert "total_questions" in result_dict
        assert "positive_count" in result_dict
        assert "negative_count" in result_dict


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
