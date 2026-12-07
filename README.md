# 借弦 · 吉他琴桥琴弦张力换套审核

近禾社区吉他教室有三架用于借还的练习琴。检查员以前用单列弦长查表预估张力，很难同时判断弦距；未开封的弦套常被多个工单预留，归还库的人也会漏附原台实测。此后端用同桥型工作台历史训练双输出回归，核对实物套装编号并记录调音，核签人确认琴可归借用架。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18636/health
docker compose down -v --remove-orphans
```

网关 18636，API 19636，PostgreSQL 18136。Python 3.11、FastAPI、SQL 工作队列、Redis 心跳、Nginx。契约 `/openapi.json`。在 `backend` 安装 requirements，设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 后本地启动 Uvicorn 和 `python -m core.queue_worker`。默认 `SEED_DEMO=true`。admin、operator、viewer 口令分别为 admin-wangxu-demo、operator-wangxu-demo、viewer-wangxu-demo。管理员维护台架参照和归架，操作员领套、作业和调音，三角色可查询。

1. 08:30 核对 `GT-101` 固定琴桥和 `KIT-16` 同类弦套。
2. 08:40 根据封套 `PKG-016` 开换套单，桥型不兼容时退回。
3. 09:00 历史 48 次工作台预估弦组总张力与弦距。
4. 09:40 安装时同时扫描原封套和本单工作表。
5. 10:00 首次调音 `TUNE-WRONG` 出现偏差，归架被阻止。
6. 10:15 录第二次实际调音 `TUNE-FINAL`，另一人出 `LOAN-016` 并归架。

偏最小二乘 PLS 用带内部缩放的三成分模型，输入弦长与弦套规格附件，输出张力和弦距。每类至少 20 次同桥台数据，所有输入须落在实际训练范围内。归架用最后一次现场测量，保留失败的先前测量。演示数值为仿真量测。状态在迁移 010/020、`orders.py`、`installation.py` 和 `clearance.py`。许可证见 LICENSE。

## 盲测评分

`bench_histories` 可在录入时同时填写 `instrument_code`（琴号）与 `kit_code`（弦批号），两号齐全的记录才参与盲测划分，缺任一号的旧记录始终留在拟合侧。同琴号或同弦批号的记录用并查集合并为一个连通分量，任何分量都不会被拆到拟合、盲测两边（迁移 040）。

`POST /blind-scores?bridge=fixed|floating`（operator/admin）按桥型执行一次评分：

1. 分量上做动态规划选盲测集，盲测量最贴近总量两成，并列时优先覆盖更多不同弦批号，再按分量编号确定性决胜；拟合侧不足 20 行、无可盲测记录或任一分量大到无法划分时返回 409，**不写入成绩**。
2. 仅用拟合侧训练三成分 PLS，逐点预测盲测记录；任一点超出拟合侧特征范围或拟合语料秩不足即估不全，返回 409，**不写入成绩**。
3. 成功后分别落库张力与弦距的平均绝对误差（`tension_mae`、`action_mae`）以及两侧记录编号、盲测弦批数，`GET /blind-scores` 可按桥型查询。

迟到的更正走 `POST /bench-corrections?bridge=...`（admin），把原记录号与更正记录号登记为一对：该对在后续划分中强制同属一侧；若已有在榜成绩的拟合侧与盲测侧被这对更正连通，成绩立即撤下（`status=withdrawn`，两个 MAE 置空）。评分与更正在同一桥型的事务级咨询锁上串行，同时提交也不会挂出串批分数。

## 目录结构

```text
├── backend/                 FastAPI 应用、业务处理和后台任务
│   ├── main.py              应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile           构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt     Python 依赖清单
│   ├── core/                运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py        读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py   登录和身份查询接口
│   │   ├── jobs.py          后台任务入队与状态查询
│   │   └── queue_worker.py  从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/              练习琴库存、换弦工单、张力弦距估计和调音验收
│   │   ├── routes.py        业务 API 的路由入口
│   │   ├── bridge_book.py   登记练习琴及琴桥规格
│   │   ├── pls_model.py     用偏最小二乘估计张力和弦距
│   │   ├── blind.py         分组盲测划分、双输出 MAE 评分与更正撤分
│   │   ├── blind_routes.py  盲测成绩与迟到更正的接口
│   │   ├── orders.py        登记换弦工单和物理弦套预留
│   │   ├── clearance.py     复核实际调音记录并确认归架
│   │   ├── tasks.py         为 worker 注册本项目的异步任务
│   │   └── seed.py          准备业务演示数据
│   ├── migrations/          按编号执行的 PostgreSQL 迁移，覆盖琴桥库存、换弦工单和台架见证
│   │   ├── 001_core.sql     创建账号、审计事件和任务队列表
│   │   └── 040_blind_validation.sql  台架琴号弦批号、盲测成绩与更正表
│   └── scripts/             演示环境初始化命令
│       └── seed_demo.py     初始化演示账号并导入业务样例
├── gateway/                 Nginx 网关配置
│   └── default.conf         转发 HTTP 请求到 API，并限制登录频率
├── .env.example             本地启动所需的环境变量示例
└── docker-compose.yml       编排网关、API、worker、PostgreSQL 与 Redis
```
