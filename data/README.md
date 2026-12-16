# 在线编程题库与数据集

## 推荐 APPS (Automated Programming Progress Standard)
- 官方项目与下载入口：https://github.com/hendrycks/apps
- Hugging Face：https://huggingface.co/datasets/codeparrot/apps
- 论文：https://arxiv.org/abs/2105.09938
- 10,000 道编程题（train/test 各 5,000），包括题面、参考解答、输入输出测试及难度。仅导入兼容 stdin/stdout 的子集。

本包已自编 8 道演示题、25 个测试用例（`oj_problems.json`）及私有参考解答（`demo_solutions.json`），不是 APPS 数据。未下载整套数据。先检查原题的许可和分发条件；外部题库、参考解答和隐藏测试用例不得暴露到网页或直接上传 GitHub。

### 路线 A：下载原始文件
从官方 README 下载并解压 APPS 数据至 `data/raw/apps/`，确认 `train/<problem_id>/question.txt`、`input_output.json`、`solutions.json` 等文件存在。

```bash
python -m scripts.import_apps data/raw/apps/train --split train --limit 100
```

### 路线 B：Hugging Face 流式读取（可选依赖）
```bash
pip install datasets
python -m scripts.import_apps hf --split train --limit 100
```

生成 `data/apps_problems.json`（候选题库）和 `data/raw/apps_reference_solutions.json`（私有参考解答，最多 3 个/题）。跳过函数式题目和非字符串输入输出，最多 10 个用例/题；首个用例被选为本地公开示例（不保证是原题公开示例）。不能支持特殊判题、浮点容差、多个有效解等全部原始题型。

将 `.env` 中 `OJ_CATALOG_PATH=data/apps_problems.json`，重启 API 和 judge。先运行参考解答验证：
```bash
python -m scripts.verify_catalog --catalog data/apps_problems.json --refs data/raw/apps_reference_solutions.json --accepted-catalog data/raw/apps_verified.json --out results/apps_validation.json
```

检查验证日志并人工审核题目适用性。只有确认可用的题目才用于业务演示；如切换至 `data/raw/apps_verified.json`，同步修改 `.env` 并重启 API/judge。旧提交保存题库内容哈希，变更后的题库不会悄悄改变历史结果；未完成的旧版本提交应在原题库版本完成后再切换。

## 备选：Google DeepMind CodeContests
https://github.com/google-deepmind/code_contests

包含正确与错误解答及多类测试用例，适合后续更大规模验证；当前未实现其格式导入。先完成 APPS 小规模验证再扩大题库。
