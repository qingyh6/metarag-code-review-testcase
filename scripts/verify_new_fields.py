#!/usr/bin/env python3
"""
验证新生成的知识库是否包含详细的测试用例字段
"""
import json
import sys
from pathlib import Path

def verify_kb_fields(kb_path: str):
    """验证知识库文件是否包含新字段"""
    kb_path = Path(kb_path)
    
    if not kb_path.exists():
        print(f"❌ 文件不存在: {kb_path}")
        return False
    
    print(f"📄 检查文件: {kb_path}")
    
    with open(kb_path, 'r', encoding='utf-8') as f:
        kb_data = json.load(f)
    
    entries = kb_data.get("entries", [])
    if not entries:
        print("❌ 知识库中没有entries")
        return False
    
    print(f"✅ 找到 {len(entries)} 个entries")
    
    # 检查第一个entry是否包含新字段
    first_entry = entries[0]
    new_fields = [
        "pre_conditions",
        "test_steps", 
        "expected_result",
        "expected_results",
        "scenario_title",
        "category",
        "priority"
    ]
    
    print("\n📋 检查新字段:")
    has_all_fields = True
    for field in new_fields:
        if field in first_entry:
            value = first_entry[field]
            if value:  # 检查是否有值
                print(f"  ✅ {field}: {type(value).__name__} (有值)")
                if isinstance(value, list) and len(value) > 0:
                    print(f"     示例: {value[0][:50]}...")
                elif isinstance(value, str) and len(value) > 0:
                    print(f"     示例: {value[:50]}...")
            else:
                print(f"  ⚠️  {field}: 存在但为空")
        else:
            print(f"  ❌ {field}: 不存在")
            has_all_fields = False
    
    # 统计有多少entries包含新字段
    entries_with_fields = 0
    for entry in entries[:10]:  # 只检查前10个
        if all(field in entry for field in new_fields):
            entries_with_fields += 1
    
    print(f"\n📊 统计: 前10个entries中，{entries_with_fields}个包含所有新字段")
    
    return has_all_fields

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python scripts/verify_new_fields.py <知识库JSON文件路径>")
        sys.exit(1)
    
    kb_path = sys.argv[1]
    success = verify_kb_fields(kb_path)
    sys.exit(0 if success else 1)







