# 赛事编排协作台

赛事经理、裁判组和参赛队伍协同编排赛程、登记比赛成绩、处理争议申诉并生成最终排名。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 赛事管理 | `event` | 赛事 | 赛事名称、赛事类型、主办单位 |
| 参赛队伍 | `team` | 队伍 | 队伍名称、队长姓名、成员数量 |
| 赛程编排 | `schedule` | 赛程单 | 关联赛事、轮次、比赛日期 |
| 成绩登记 | `score` | 成绩单 | 关联赛程、队伍名称、得分项 |
| 排名统计 | `ranking` | 排名单 | 关联赛事、队伍名称、总积分 |
| 争议申诉 | `protest` | 申诉单 | 申诉队伍、关联赛程、申诉理由 |
| 场地管理 | `venue` | 场地 | 场地名称、场地类型、容纳人数 |
| 裁判管理 | `referee` | 裁判 | 裁判姓名、裁判级别、擅长项目 |
| 器材管理 | `equipment` | 器材 | 器材名称、规格型号、持用数量 |
| 志愿者管理 | `volunteer` | 志愿者 | 姓名、性别、联系电话 |
| 媒体管理 | `media` | 媒体申请 | 媒体名称、采访类型、申请日期 |
| 直播管理 | `broadcast` | 直播单 | 关联赛程、直播平台、解说人员 |
| 开闭幕式 | `ceremony` | 仪式单 | 仪式类型、举办日期、举办场地 |
| 兴奋剂检测 | `doping` | 检测单 | 受检队伍、受检人员、检测项目 |
| 医疗保障 | `medical` | 医疗记录 | 患者姓名、所属队伍、伤病类型 |
| 安保管理 | `security` | 安保单 | 安保区域、安保人员、执勤时段、入场入口、入场核验数量、最近核验回执 |
| 票务管理 | `ticket` | 票务单 | 关联场地、票种类型、发行数量、批次编号、入场入口、发布票额、已入场数量 |
| 入场核验 | `verification` | 核验记录 | 批次编号、票号、入场入口、回执编号、入场时间、提交标识 |
| 赞助商管理 | `sponsor` | 赞助单 | 赞助商名称、赞助金额、赞助形式 |
| 队伍报到 | `team_checkin` | 报到单 | 队伍名称、报到日期、报到人员 |
| 证书制作 | `certificate` | 证书单 | 获奖队伍、证书类型、颁发日期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 后端各业务模块位于 `backend/app/services/`，业务字段及动作由各服务声明。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 入口核验与票额发布

票务单登记「发行数量」后，需要先用 `发布票额` 动作发布「已发行票额」并指定「入场入口」，
入口岗才能按票额办理入场并生成入口核验回执。

- 安保单动作 `核验入场`：请求体可直接带 `票号 / 入场入口 / 提交标识 / 阶段`，
  也可把参数写进 `remark`。`阶段=scan` 只扫码不形成入场，默认 `confirm` 完成入场。
- 同一提交标识重复提交（断线重试）返回原回执，只记一次入场；同一票号换提交标识也不重复记。
- 批次入口为东门时，在西门提交核验会被拦截，不形成入场。
- 票务动作 `撤回批次` 读取实际核验：已入场回执保留，扫码未完成的记录和未使用票作废，
  撤回结论写入票务单的「撤回核验快照 / 撤回结果」。
- 回执保存入场当时的批次快照（批次编号、票种、入口、发布票额），
  票务单和安保单都保留核验记录，换岗后可按批次追溯已入场那一票。

专用接口：

```text
POST /api/entry/batches/{ticket_id}/publish   发布已发行票额
POST /api/entry/batches/{ticket_id}/revoke    撤回批次（读取实际核验）
GET  /api/entry/batches/{ticket_id}           批次核验汇总与追溯
POST /api/entry/verify                        提交入场核验（stage=scan|confirm）
POST /api/entry/verifications/{id}/confirm    确认扫码中的核验
GET  /api/entry/verifications                 按批次/入口/票号/状态查询回执
GET  /api/entry/security/{security_id}        入口岗回执与批次快照
```
