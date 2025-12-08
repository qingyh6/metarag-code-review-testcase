# 飞书提测申请通知功能

## 功能概述

本功能可以自动读取变更影响分析文件（`change_impact_analysis.txt` 或 `change_impact_analysis.json`），使用大语言模型优化内容后，以富文本卡片的形式发送到飞书测试群组。

## 功能特点

- ✅ 自动解析变更影响分析文件
- ✅ 使用LLM优化变更摘要、测试范围、风险描述等内容
- ✅ 生成专业的飞书卡片消息
- ✅ 支持风险级别自动评估（高风险/中风险/低风险）
- ✅ 支持自定义飞书Webhook URL
- ✅ 支持禁用LLM优化（直接使用原始数据）

## 配置要求

### 1. 飞书Webhook URL配置

在 `config/settings.py` 文件中配置飞书机器人Webhook URL：

```python
# 飞书集成配置
# 请在此处配置您的飞书机器人Webhook URL
FEISHU_WEBHOOK_URL: str = os.getenv("FEISHU_WEBHOOK_URL", "https://open.feishu.cn/open-apis/bot/v2/hook/your-webhook-url")
```

将 `"https://open.feishu.cn/open-apis/bot/v2/hook/your-webhook-url"` 替换为您的实际Webhook URL。

### 2. 获取飞书Webhook URL

1. 在飞书群组中添加自定义机器人
2. 获取机器人的Webhook URL
3. 将URL配置到 `config/settings.py` 中的 `FEISHU_WEBHOOK_URL`

### 3. LLM配置（可选，用于内容优化）

如果使用LLM优化功能，需要在 `config/settings.py` 中配置：

```python
# LLM配置 - 豆包（Doubao）
ARK_API_KEY: str = os.getenv("ARK_API_KEY", "your-ark-api-key")
ARK_BASE_URL: str = os.getenv("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")
DEFAULT_MODEL: str = os.getenv("DEFAULT_MODEL", "doubao-seed-1-6-vision-250815")
```

或者通过环境变量配置（推荐，避免将敏感信息提交到代码库）。

## 使用方法

### 基本用法

```bash
python scripts/send_feishu_notification.py \
    --analysis-file ./change_impact_analysis.txt \
    --repository ai-code-review-helper \
    --pr-title "功能优化:改进代码审查流程" \
    --developer developer@example.com
```

### 完整参数示例

```bash
python scripts/send_feishu_notification.py \
    --analysis-file ./change_impact_analysis.json \
    --repository ai-code-review-helper \
    --pr-title "订单模块重构" \
    --developer developer@example.com \
    --webhook-url https://open.feishu.cn/open-apis/bot/v2/hook/xxx \
    --pr-url https://github.com/your-repo/pull/123 \
    --model doubao-seed-1-6-vision-250815
```

### 禁用LLM优化

如果不想使用LLM优化，可以直接使用原始数据：

```bash
python scripts/send_feishu_notification.py \
    --analysis-file ./change_impact_analysis.txt \
    --repository ai-code-review-helper \
    --pr-title "功能优化" \
    --developer developer@example.com \
    --no-optimize
```

## 参数说明

| 参数 | 必需 | 说明 |
|------|------|------|
| `--analysis-file` | ✅ | 变更影响分析文件路径（.txt 或 .json） |
| `--repository` | ✅ | 仓库名称 |
| `--pr-title` | ✅ | PR/MR标题 |
| `--developer` | ✅ | 开发者邮箱 |
| `--webhook-url` | ❌ | 飞书机器人Webhook URL（可选，默认从config/settings.py获取） |
| `--pr-url` | ❌ | PR链接（可选，会在卡片中添加"查看详情"按钮） |
| `--no-optimize` | ❌ | 禁用LLM优化，直接使用原始数据 |
| `--model` | ❌ | LLM模型名称（可选，默认使用配置中的模型） |

## 飞书卡片内容

发送的飞书卡片包含以下内容：

1. **变更影响评估** - 提示信息
2. **项目详情** - 仓库、PR/MR、开发者
3. **变更摘要** - LLM优化后的变更说明
4. **推荐测试范围 (AI生成)** - 分类的测试场景
   - 正常场景
   - 异常场景
   - 回归场景
5. **核心功能** - 涉及的核心功能列表
6. **关联风险** - 识别出的风险项
7. **变更风险评估** - 风险级别和原因说明
8. **操作按钮**
   - 确认接单(生成用例) - 绿色按钮
   - 驳回(风险过高/描述不清) - 红色按钮
   - 查看详情 - 链接到PR（如果提供了PR URL）

## 风险级别判断

系统会根据以下规则自动判断风险级别：

- **高风险**: 存在高风险函数，或修改文件数 > 5，或修改函数数 > 20
- **中风险**: 修改文件数 > 2，或修改函数数 > 10
- **低风险**: 其他情况

风险级别会影响卡片头部的颜色：
- 高风险：红色
- 中风险：橙色
- 低风险：绿色

## LLM优化功能

当启用LLM优化时（默认启用），系统会使用大语言模型优化以下内容：

1. **变更摘要** - 生成简洁专业的变更说明
2. **测试范围** - 精简和优化测试场景描述
3. **风险描述** - 优化风险描述，使其更清晰可操作
4. **标题生成** - 根据PR标题和修改文件生成合适的标题

## 工作流程

```
1. 解析变更影响分析文件
   ↓
2. 提取关键信息（统计、测试范围、风险等）
   ↓
3. 使用LLM优化内容（可选）
   ↓
4. 生成飞书卡片消息
   ↓
5. 发送到飞书群组
```

## 故障排查

### 1. Webhook URL未设置

**错误**: `飞书Webhook URL未设置`

**解决**: 在 `config/settings.py` 中配置 `FEISHU_WEBHOOK_URL` 或使用 `--webhook-url` 参数

### 2. LLM优化失败

**现象**: 提示 "LLM优化失败"

**解决**: 
- 检查 `ARK_API_KEY` 是否正确配置
- 检查网络连接
- 使用 `--no-optimize` 跳过LLM优化

### 3. 文件解析失败

**错误**: `变更影响分析文件不存在`

**解决**: 确保分析文件路径正确，文件存在且可读

## 示例输出

成功发送后，会看到类似以下输出：

```
================================================================================
飞书提测申请通知发送工具
================================================================================

📖 步骤 1/4: 解析变更影响分析文件...
  ✅ 解析完成
  - 修改文件数: 4
  - 修改函数数: 17
  - 测试场景数: 3
  - 风险级别: medium

🤖 步骤 2/4: 使用LLM优化内容...
  - 优化变更摘要...
  - 优化测试范围...
  - 优化风险描述...
  - 生成标题...
  ✅ LLM优化完成

📝 步骤 3/4: 准备飞书消息...
  - 标题: 订单模块 - 重构
  - 仓库: ai-code-review-helper
  - PR标题: 功能优化:改进代码审查流程
  - 开发者: developer@example.com
  - 风险级别: medium

📤 步骤 4/4: 发送飞书通知...
  ✅ 飞书通知发送成功！

================================================================================
完成
================================================================================
```

## 集成到CI/CD

可以将此脚本集成到CI/CD流程中，在PR合并或代码变更后自动发送通知：

```yaml
# GitHub Actions 示例
- name: 发送飞书通知
  run: |
    python scripts/send_feishu_notification.py \
      --analysis-file ./change_impact_analysis.txt \
      --repository ${{ github.repository }} \
      --pr-title "${{ github.event.pull_request.title }}" \
      --developer ${{ github.event.pull_request.user.email }} \
      --pr-url ${{ github.event.pull_request.html_url }} \
      --webhook-url ${{ secrets.FEISHU_WEBHOOK_URL }}
  env:
    ARK_API_KEY: ${{ secrets.ARK_API_KEY }}
```

**注意**: 在CI/CD环境中，建议使用 `--webhook-url` 参数传入Webhook URL，而不是修改配置文件。

## 相关文件

- `src/utils/feishu_notifier.py` - 飞书通知模块
- `src/utils/change_impact_parser.py` - 变更影响分析解析器
- `src/utils/llm_optimizer.py` - LLM内容优化器
- `scripts/send_feishu_notification.py` - 主脚本
- `config/settings.py` - 配置文件

