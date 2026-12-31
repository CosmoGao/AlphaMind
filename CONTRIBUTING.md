# 提交与评审

从最新主分支创建独立工作分支，一个变更目标一个 PR。正文说明范围、如何复现、实际结果、未覆盖项与可能影响。审查意见在同一分支追加修复，以最新提交重新验证。不要直接推送主分支。

按[目录约定](AGENTS.md)组织领域、数据、模型和接口代码，配套更新迁移、测试和文档。依赖通过 `uv add`、`uv remove` 或编辑项目文件后 `uv lock` 更新；复核锁文件来源和版本，禁止手改哈希或写入私有索引。迁移使用空的隔离开发库生成，人工复核约束、触发器和回滚步骤。

## 提交前清单

- [ ] 确认只使用合成数据。检查新增文件、路径、注释、输出和锁文件，不包含受限数据、交易账户、持仓、密钥、内部域名、机器信息、私人策略或未授权的许可文件。
- [ ] 证明修订追加、先筛可用时点再选版、冻结回读和重复导入不变。双模拟运行时切换隔离，失败零信号，基线不依赖模型。
- [ ] 从仓库根目录运行下列检查，暂存后逐行复核差异。扫描器按常见模式识别风险，不能判断数据来源、授权或业务敏感性。
- [ ] 只在隔离项目验证启停、卷持久化和清理。禁止连接真实模型、券商或已有服务。

```bash
uv sync --locked --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -v
bash scripts/verify_compose_e2e.sh
git status --short
git diff --cached --check
git diff --cached
python3 scripts/verify_public_diff.py --staged
python3 scripts/verify_public_diff.py --base origin/main
```

暂存模式读取索引中的实际内容。基线模式从共同祖先检查到工作树，并包含未忽略的新文件。PR 检查使用完整历史、锁定依赖和专用数据库服务，不发布镜像。
