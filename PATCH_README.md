# LLM 参数补丁包 · 覆盖说明（一页）

> 适用：Windows `C:\multi_asset_demo`，代码基线 `main@5be03d3`，Python 3.13 + 项目内 `.venv`。
> 目的：把正式实验的 LLM 请求参数改为 `deepseek-flash` / `temperature=0.1` / `max_tokens=4096` / 思考模式关闭，并支持从项目根目录 `.env` 自动读取 Key。

## 1. 包里有什么（6 个文件）

| 文件 | 作用 |
| --- | --- |
| `config/llm_params.json` | 新增；LLM 请求参数（当前标记 `PENDING_PRE_EXPERIMENT`，`model_version_binding.observed=null`） |
| `llm_decision/client.py` | 改为从 `config/llm_params.json` 读取参数；导入时自动加载根目录 `.env` |
| `requirements.txt` | 新增 `matplotlib>=3.7` |
| `tests/test_llm_decision_offline.py` | 断言同步为 `temperature=0.1`、`max_tokens=4096` |
| `README.md` | 依赖列表补充 Matplotlib |
| `stage4/README.md` | Live 参数说明更新 |

本包**不含**：`.env`、`data/`、`results/`、`.venv/`、冒烟配置、实验结果。覆盖不会影响你的密钥和历史结果。

## 2. 覆盖前备份

```powershell
cd C:\multi_asset_demo
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$bak = "backup\llm_params_$stamp"
New-Item -ItemType Directory -Force -Path $bak | Out-Null
$files = @(
  "config\llm_params.json",
  "llm_decision\client.py",
  "requirements.txt",
  "tests\test_llm_decision_offline.py",
  "README.md",
  "stage4\README.md"
)
foreach ($f in $files) {
  if (Test-Path $f) {
    $dst = Join-Path $bak $f
    New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
    Copy-Item $f $dst -Force
  }
}
Write-Host "备份完成: $bak"
```

**成功**：输出 `备份完成: backup\llm_params_2026xxxx_xxxxxx`。
**出错**：权限不足时用管理员 PowerShell；确认当前目录是 `C:\multi_asset_demo`。

## 3. 覆盖

把 `llm_params_patch.zip` 放在项目根目录，执行：

```powershell
Expand-Archive -Path .\llm_params_patch.zip -DestinationPath . -Force
git status --short
```

**成功**：`git status --short` 恰好 6 个文件（1 新增 + 5 修改），且路径为 `config/llm_params.json`、`llm_decision/client.py` 等，**不是** `llm_params_patch\config\...`。
**出错**：若多出一层目录，把 `llm_params_patch\*` 里的内容移到项目根目录；若文件被占用，关闭编辑器/预览后重试。

## 4. 安装依赖并验证

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -c "from llm_decision.client import PARAMS; print(PARAMS['model'], PARAMS['temperature'], PARAMS['max_tokens'], PARAMS['thinking_mode'])"
.\.venv\Scripts\python.exe -m pytest tests\test_llm_decision_offline.py -q
```

**成功**：
- pip 最后一行 `Successfully installed ...` 或全部 `Requirement already satisfied`；
- `deepseek-flash 0.1 4096 disabled`；
- pytest 输出 `passed`，无 `failed`。

**出错**：
- `ModuleNotFoundError: matplotlib` → 重新执行第一条；网络慢加 `-i https://pypi.tuna.tsinghua.edu.cn/simple`；
- 参数仍是旧值 → 确认 `config\llm_params.json` 存在且内容正确；
- pytest 失败 → 确认 6 个文件都已覆盖，必要时从第 2 节备份回滚重来。

## 5. 回滚

```powershell
cd C:\multi_asset_demo
Copy-Item -Recurse -Force "backup\llm_params_2026xxxx_xxxxxx\*" .
```

把备份目录名换成第 2 节实际输出的那个。回滚后再跑一次第 4 节的参数打印，确认恢复为旧值。

## 6. 注意

1. `config/llm_params.json` 的 `_status` 是 `PENDING_PRE_EXPERIMENT`；若负责人要求，用 4 次冒烟返回的 `response.model` 原值回填 `model_version_binding.observed`（只改这一项，不改 `model`）。
2. 正式运行期间不要再改本包涉及的任何文件，否则断点恢复会拒绝或结果不可比。
3. `.env` 单独创建（见《Windows 正式实验操作单》第 2 节），本包不包含、也不会覆盖它。
