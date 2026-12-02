# 街头演出公用场位驻足观察排程

星堤公共文化服务站五人街演场位协调组，负责开放广场和步行街的公共演出档期的纯后端工作流。巡场员只记场地类别、时段、演出时长档和观众驻足档。交叉表需要手工拼接，常见时段挤占观察名额，跨场地的相同活动模式也难被连续观察。向公益场位协调员交接典型场次画像、稀有组合及分场地和时段的巡场观察顺序。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18314/healthz
curl --fail http://127.0.0.1:18314/api/workflow
```

直接访问 API 使用端口 19314，通过网关使用 18314，PostgreSQL 映射至 17814。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `xingdi-public-performances-B31.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-busker-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/public-performance-session-categories` 定位 `xingdi-public-performances-B31.csv`。自有批次通过 `POST /api/public-performance-session-categories` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 K-modes 类别聚类 指标 `holdout_mean_mismatch_share`。门槛为 ≤ 0.22，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18314/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-busker-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/busker-observation-rounds?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

星堤协调组定期从三类公共场位的观察卡中抽样，输入为五个非私密类别，不含表演者姓名或许可证编号。样本名为 `xingdi-public-performances-B31.csv`，模拟三种常见场次画像及少量跨时段、跨驻足档组合。用审批后的排程给值班组分配下一轮观察。

K-modes 对两个类别向量计算字段不匹配数，用组内众数更新画像。众数并列按类别值顺序固定选择。在 15 次固定种子初始化中比较拟合总错配，采用最低者，将画像按众数组合排序后命名。留出评价为每场次相对所属画像的平均字段错配比例，高度偏离或与多个画像同样吻合进入复看。缺少足量类别组合或无法产生所需数量的稳定非空画像会导致作业失败。

`capacity` 计一次公共场次观察名额。每个场地类别、时段及画像组合先选一条接近画像的参考，分配时优先覆盖前面较少安排的画像和场地时段，有额外名额才加入同一组合的特殊对照。计划只对公共运营场景中匿名记录的驻足模式做取样。

验收可比较容量 0、5 下的安排数量及组合覆盖，核对输入中所有场次类别完全相同时无法拟合，打乱样本顺序后对照每条记录的画像和错配数。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `site_class` | 类别字符串 |
| `period` | 类别字符串 |
| `duration_band` | 类别字符串 |
| `audience_band` | 类别字符串 |
| `turnover_band` | 类别字符串 |

调优字段为 `pattern_count`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
