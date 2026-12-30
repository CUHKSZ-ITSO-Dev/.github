# CUHKSZ-ITSO-Dev 公共 GitHub 配置

本仓库集中维护组织内共享的 CI 工作流、共享 Action 与集中检查配置。只有主动引用本仓库共享工作流或 Action 的仓库才适用这里的规则；调用仓库只保留触发入口、共享工作流引用和必需的少量参数，检查逻辑、工具版本与集中配置在这里统一调整。

## 接入约定

- 调用入口只能引用 `CUHKSZ-ITSO-Dev/.github/.github/workflows/` 下的共享工作流，不得内联 `steps`、`run`、`shell`，不得引用外部 Action，也不得在 job 级用 `if` 按事件跳过检查。
- 业务仓库按事件和操作拆分入口：`ci.yml` 承载 PR/main 代码检查，`pr.yml` 承载 PR 规范检查，`release.yml` 承载手动发版，`stale.yml` 承载定时维护；镜像构建、预览环境、GHCR 清理等独立操作各自使用独立入口，并确保入口的全部 job 都在其触发条件下执行。
- PR 触发类型固定为 `opened`、`synchronize`、`reopened`、`ready_for_review`，不监听 `edited`。共享检查不读取 PR 标题或描述。
- 调用共享 PR 检查的入口工作流在顶层设置并发组 `entry-${{ github.workflow_ref }}-${{ github.event_name == 'pull_request' && github.ref || github.run_id }}`，仅取消同一 PR 的过期任务；push 与手动运行不取消。
- `actions/check-workflows` 校验上述入口约束、改动的工作流语法和 zizmor 安全规则；违反规则的入口在 PR 检查中失败。

## 集中检查配置

共享工作流的参数、工具版本、检查命令与路径范围集中在 `actions/ci-policy/policy.json`，按 `github.repository`、检查类型和可选的 `check-profile` 选择。已登记仓库传入的旧 `with` 参数不覆盖集中配置；多配置调用方通过 `check-profile` 选择固定 profile；未登记的共享调用方继续使用调用参数。登记仓库与 profile 以该文件为准，新增仓库或模块时同步维护配置，不把所有仓库强行套用同一组参数。

- `actions/ci-policy`：读取集中配置。
- `actions/ci-scope`：统一变更范围判断，保留重命名前后路径；检测失败、结果缺失或达到文件列表上限时执行完整检查；`always-run-paths` 独立使用 OR；手动、定时事件执行完整检查，push 按相关路径判断。
- `actions/ci-e2e`：按 `actions/ci-e2e/ui.json`、`actions/ci-e2e/uniauth.json` 中的已核验映射选择浏览器用例；未知路径、共享夹具、证据不足或缺失选中用例时回退完整检查。
- `actions/concurrency-key`：对共享工作流的全部入参计算稳定指纹，作为并发组后缀，避免同一调用工作流的不同入参互相取消。

## 公共工作流

### PR 规范与治理

| 工作流 | 用途 |
| --- | --- |
| `pr-check.yml` | 统一检查 PR 提交数量（1–30）、Conventional Commit Message、迁移文件、工作流改动和 `permission-consumers.json` |
| `stale-pr.yml` | 标记并关闭不活跃 PR，维护 `stale` / `no-stale` 标签说明 |
| `ci-policy-check.yml` | 本仓库自身的集中配置、Action、提交检查与工作流安全校验 |
| `check-pr-commits`、`check-workflows`、`check-migration-files` | `pr-check.yml` 使用的提交、工作流和迁移文件检查 Action |
| `permission-manifest` | 按仓库源码生成或校验权限消费清单 |

### 代码与配置检查

| 工作流 | 用途 |
| --- | --- |
| `go-test.yml` | 在 GitHub-hosted runner 执行 Go Test，支持集中配置、变更闭包定向选包、分片并发和单 runner 分组 |
| `go-test-real-redis.yml` | 在 Redis / SQL Server 服务容器上执行 `manual_redis` Go 测试 |
| `golangci-lint.yml` | 统一 Go 静态检查，支持 LFS、CGO、子目录模块和路径过滤 |
| `frontend-check.yml` | 统一前端检查，支持 Node、pnpm/npm、缓存、Playwright、路径过滤、集中 profile、分片与容器化浏览器环境 |
| `python-uv-check.yml` | 统一 Python uv 检查，支持依赖安装、环境变量注入、集中 profile 与路径过滤 |
| `python-uv-redis-rabbitmq-check.yml` | 带 Redis / RabbitMQ 服务的 Python uv 集成检查 |
| `python-golden-check.yml` | 启动 Tika 服务并执行 Python 基线比对 |
| `rust-check.yml` | 统一 Rust 检查，支持工具链版本、准备命令、环境变量与路径过滤 |
| `container-check.yml` | 统一容器镜像构建与容器测试检查 |
| `dev-seed-check.yml` | 执行开发种子检查脚本 |
| `helm-check.yml` | Cluster Chart 检查、版本固定和交付契约验证 |
| `migration-check.yml` | PostgreSQL / SQL Server 迁移检查，保护历史迁移不可修改或删除，按配置执行 schema 契约与回滚验证 |
| `config-contract-check.yml` | 校验业务仓库配置契约元数据，并确认代码读取的配置键均已声明 |
| `service-config-check.yml` | 校验 Config 仓库服务配置的 schema、默认值与环境覆盖 |

### 镜像、发布与制品

| 工作流 | 用途 |
| --- | --- |
| `docker-build-push.yml` | 统一 Docker 镜像构建与推送，支持按需 checkout ref、Git 元数据、LFS 拉取和构建参数 |
| `path-guarded-docker-build.yml` | 带路径过滤的镜像构建与推送 |
| `docker-package-by-time.yml` | 生成时间版本标签，按需清理旧镜像并调用共享 Docker 构建流程 |
| `path-guarded-docker-package.yml` | 带路径过滤的时间版本镜像发布 |
| `frontend-docker-build-push.yml` | 前端构建后构建并推送 Docker 镜像，可按需生成同源 `version-data.json` |
| `ghcr-cleanup-container-versions.yml` | 清理 GHCR 容器包旧版本，默认保留最新 5 个版本 |
| `ghcr-cleanup-untagged.yml` | 清理 GHCR 中无 tag 的孤儿版本 |
| `release-service.yml` | 按通用服务发布约定准备 tag 与 draft Release、构建镜像、生成并上传发布清单、校验后发布 |
| `release-uniauth.yml` | UniAuth 的双镜像发布流程 |
| `release-sandbox.yml` | Sandbox 双镜像构建、测试、发布清单与 draft Release 发布 |
| `release-lifecycle`、`release-manifest` | Release tag / draft 生命周期、发布清单生成与校验 |

### Cluster 与 DevPortal

| 工作流 | 用途 |
| --- | --- |
| `cluster-chart-version-check.yml` | 检查 Chart 内容变更是否提升版本 |
| `cluster-release-values-pr.yml` | 校验并创建 UAT / prod 发布 values PR |
| `cluster-record-uat-acceptance.yml` | 写入 UAT 验收记录 |
| `cluster-helm-publish.yml` | 发布平台 Helm Chart |
| `cluster-facility-ui-publish.yml` | 构建并发布 facility UI 镜像 |
| `cluster-infrastructure-version-audit.yml` | 核对基础设施组件的最新稳定版本 |
| `devportal-cli-check.yml` | DevPortal CLI 跨平台检查 |
| `devportal-cli-image.yml` | 构建并推送 DevPortal CLI 多架构镜像 |
| `devportal-cli-release.yml` | 发布 DevPortal CLI 到 npm 并创建 tag |
| `devportal-frontend-check.yml` | DevPortal 前端检查 |

### 共享 Action 索引

`check-migration-files`、`check-pr-commits`、`check-workflows`、`ci-e2e`、`ci-policy`、`ci-resources`、`ci-scope`、`concurrency-key`、`config-contract-check`、`frontend-runtime`、`go-disk-space`、`go-test-hosted`、`go-test-plan`、`permission-manifest`、`release-lifecycle`、`release-manifest`、`service-config-check`。Action 的输入、输出和实现见各目录 `action.yml`。

## Release 发布流程（immutable releases）

Release 一旦 published，asset 不可新增或修改。发布统一走 draft 流程：

1. 发版账号准备 SemVer tag（`vX.Y.Z` 或 `-rc.N`，不移动历史 tag），或在 `main` 上触发时留空 `release_tag`，由共享工作流按最新正式 GitHub Release 的 patch+1 自动创建下一个 tag；非 `main` 自动生成会被拒绝。调用仓库的 release job 必须授予 `contents: write`。
2. 共享 `release-service.yml`、`release-uniauth.yml` 或 `release-sandbox.yml` 在 Release 不存在时创建 draft Release，使用 GitHub 自动生成的 `## What's Changed` notes（`--verify-tag` 要求 tag 已存在）；已有 draft 直接使用；已 published 的 Release 明确失败，不创建也不覆盖。
3. 共享工作流校验 Release 为 draft 且 notes 非空，构建镜像并生成 `release-manifest.json`，将 manifest 上传到该 draft Release；`publish` 模式校验 asset 存在后执行 `gh release edit --draft=false`。构建、上传或校验失败时 Release 保持 draft。
4. 发布链路不依赖 `main` 的 CI，也不等待 push/PR 检查结果；`workflow_dispatch` 只执行 release job，是否发布只由 tag、draft Release、build 和 manifest 校验决定。
5. 手动补构建只允许作用于 draft Release；已 published 时拒绝覆盖，缺少 manifest 时按不可变限制走新 tag 的 draft 流程。
6. `release-manifest.json` 只包含镜像 digest、commit、迁移清单与发布元数据；配置由 Config 仓库和 OpenBao / ExternalSecret 独立管理。

## 权限消费清单

`schemaVersion` 为 1 的 `permission-consumers.json` 由共享 `pr-check.yml` 调用 `actions/permission-manifest` 按源码生成并校验；手工修改清单会在 PR 检查失败。清单只记录权限点键、匹配方式、仓库/服务标识与证据位置，不参与判权。

- 消费仓库不新增独立权限清单工作流。共享 `pr-check.yml` 按 `actions/permission-manifest/repositories.json` 的集中登记自动匹配仓库与服务，消费仓库只维护根目录清单。
- 源码中的能力常量、权限调用点、`FEATURE_IDS` 与 UniAuth 权限目录是自动提取来源；常量经跨文件解析，注释、测试目录与生成的文件目录不进入证据。
- `Gateway` 的代理服务名来自运行配置，源码只能确定固定入口；`proxy_host_map` 中的服务名维护在 Gateway 的 `permission-consumers.services`，工作流通过 `services-file` 传入并校验，新增或删除代理服务时同步更新该文件。
- UniAuth 的嵌入快照 `uniauth-gf/internal/permissionconsumer/data/consumers.json` 由各仓库清单汇总。修改任一消费方清单后执行 `actions/permission-manifest/aggregate.py` 汇总；脚本按仓库、服务、匹配方式稳定排序并拒绝重复条目。

## 普通 PR 的迁移文件门禁

`actions/check-migration-files` 从集中配置读取 `migration-files`，检查六位连续编号、up/down 配对、并发索引单语句，以及基线已有 SQL 不可删除、改名或改写。

- 按 `dialect` 对新增或修改的 up 迁移执行锁表 / 阻塞风险检查：PostgreSQL 使用固定版本 squawk（排除纯风格规则，保留并发索引、锁等待与语句超时、非空字段和约束验证等规则；确需豁免时在迁移内写 `-- squawk-ignore-file` 并说明原因）；SQL Server 禁止未带 `WITH (ONLINE = ON)` 的 `CREATE INDEX`、`DROP INDEX`、`ALTER TABLE ... ALTER COLUMN`、`TRUNCATE TABLE`（确需豁免时写 `-- migration-lint: allow-blocking` 并说明原因）。
- 风险扫描只作用于相对基线新增或修改的 up 文件；无基线提交（手动触发或新分支）跳过风险扫描。
- `schema-contract` 与迁移 SQL 的 `.gitattributes` 文本属性检查按仓库配置开启；完整回滚到 0 再重放同样由配置控制。
- `migration-check.yml` 执行空库迁移、重复执行、schema 契约、业务表校验与按配置的回滚验证。
- 候选分支不能通过修改自己的校验脚本绕过规则；真实数据库 up/down 与 SQL 行为仍由数据库回归及部署前验证负责。

## 开发服标签发布协议

开发服发布由 DevPortal Controller 统一管理。Controller 轮询 PR 上的 `auto-deploy-to-dev-server` 标签，构建不可变镜像、推送到 GHCR，并只更新目标 Deployment 的匹配容器；不修改 Cluster 仓库，Argo 对开发服镜像字段忽略差异。各服务仓库不再运行开发部署工作流，GitHub Actions 只保留代码检查与标签 / 正式版本所需的镜像发布。

- 每个服务同时只有一个有效目标。同一仓库误标记多个 PR 时，以最近更新的开放 PR 为准；标签移除、PR 关闭或合并后，Controller 恢复最新 `main` 镜像。
- Chat 与 UniAuth 的临时数据库、迁移、运行指针与回滚由 DevPortal 原生控制面管理；历史 GitOps Hook 队列和槽位控制器不再参与运行时发布。
- 构建工具、GitOps 写入、镜像仓库凭据与前端依赖缓存由集群和 DevPortal 统一维护；发布过程和错误统一在 `/dev/` 查询。

## CI 运行环境与资源

- 语言版本、检查命令与路径过滤集中在 `actions/ci-policy/policy.json`；外部 Actions 使用可自动更新的主版本标签或上游默认分支，同一 Action 在各文件中保持同一引用，由 `test_workflow_contract.py` 校验。工具二进制（actionlint、squawk、zizmor、govulncheck 等）固定版本并校验摘要。
- Go Test 支持依赖闭包定向选包、push 范围核对、分片并发与 `single-runner` 分组。依赖、工作区、vendor 或证据不足时回退全量；手动、定时触发执行全量。需要数据库隔离的仓库在准备命令中按 `GO_TEST_GROUP_INDEX` 派生库名。
- Go Test 使用每任务独立、有容量限制的临时缓存；磁盘不足时清理不使用的 SDK、hostedtoolcache 中无关工具链和预装 Docker 镜像，恢复缓存后再次检查。编译缓存与模块缓存按工具链、依赖锁定文件和分片编号键控，LFS 缓存按对象 OID 集合键控。
- Go Test 在分片 1 执行固定版本 govulncheck 扫描模块依赖可达漏洞，命中即失败。
- `actions/ci-resources` 每 5 秒采样 runner CPU、内存及磁盘余量，输出 `CI_RESOURCE_SUMMARY` 并写入运行摘要；采样包含 runner 与临时数据库，不代表单一检查进程峰值。
- 前端浏览器环境由集中配置的 `playwright-image` 指定固定 digest 镜像，容器复用 runner 已安装的 Node、pnpm 与工作区依赖，不挂载凭据并使用独立 HOME；镜像与项目 `@playwright/test` 版本不匹配时直接失败。
- 分片并发组包含分片序号，并行分片互不取消；每个分片校验测试报告非空，空执行不视为通过，失败证据仅在失败时上传并保留七天。
- UI 全量 E2E 与核心车道的分片数、权重及定向用例映射由 `actions/ci-e2e` 和前端 profile 决定；删除对应配置即可恢复默认等分与完整执行。
- 各检查只取消同一 PR、同一调用工作流、同一入参组合的过期任务；push 不自动取消。复用工作流的并发组以 `actions/concurrency-key` 指纹结尾。
- 调用入口若在 `on.paths` 漏列文件，共享流程无法补启动该工作流；新增或修改调用入口时同步核对路径过滤与必需检查。
- 检查名称与 job 身份由 `actions/ci-policy/workflow-identities.json` 及测试保护。新增或调整门槛时，同步更新集中配置、测试和调用方入口。

## 文档入口

- [维护手册](docs/维护手册.md)：本仓库文档索引、配置位置与验证方式
- [Platform-Handbook](https://github.com/CUHKSZ-ITSO-Dev/Platform-Handbook)：跨仓库规则与契约
- [Cluster 发版手册](https://github.com/CUHKSZ-ITSO-Dev/Cluster/blob/main/docs/发版手册/README.md)：发布、验收与回滚
