# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/ChartPackView.vue      航次作业图包管理台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/chartpack.py 航次作业图包接口
│   ├── app/chartpack/           图包领域：发布版次、授权、打包、离线核验
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   ├── scripts/verify_chartpack.py  船上断网可用的独立核验脚本（仅标准库）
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
| 站点登记 | `station_register` | 监测站点 | 站点编号、站点名称、所属海域 |
| 水质监测 | `water_quality` | 水质数据 | 监测站点、水温读数、盐度读数 |
| 浮游生物调查 | `plankton_survey` | 浮游生物记录 | 调查站点、网具型号、采样深度 |
| 底栖生物调查 | `benthos_survey` | 底栖生物记录 | 调查站点、底质类型、采样工具 |
| 沉积物分析 | `sediment_analysis` | 沉积物样品 | 采样站点、采样深度、粒度组成 |
| 营养盐监测 | `nutrient_monitor` | 营养盐数据 | 监测站点、硝酸盐浓度、磷酸盐浓度 |
| 赤潮预警 | `red_tide_alert` | 赤潮记录 | 发生海域、优势藻种、藻密度 |
| 海气观测 | `meteorological_obs` | 气象数据 | 观测站点、风速读数、风向数据 |
| 海流测量 | `current_measure` | 海流数据 | 测量站点、流速数据、流向数据 |
| 生物多样性评估 | `biodiversity_index` | 评估记录 | 评估区域、Shannon指数、Simpson指数 |
| 污染源排查 | `pollution_source` | 排查记录 | 排查区域、污染类型、疑似来源 |
| 栖息地制图 | `habitat_map` | 栖息地图层 | 图层名称、覆盖海域、底质类型 |
| 设备部署 | `equipment_deploy` | 设备记录 | 设备编号、设备类型、部署站点 |
| 数据校准 | `data_calibration` | 校准记录 | 仪器编号、校准项目、标准值 |
| 调查航次 | `research_voyage` | 航次档案 | 航次编号、调查海域、起止日期 |
| 模型模拟 | `model_simulation` | 模拟记录 | 模拟主题、模型类型、输入参数 |
| 评价报告 | `assessment_report` | 报告档案 | 报告标题、监测周期、评价海域 |
| 协作单位 | `cooperation_unit` | 协作档案 | 单位名称、协作内容、协作周期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 航次作业图包

栖息地制图的 CSV 只有条目，无法随船离线核对。航次作业图包按「整版发布、
整版打包」组织，保证边界图层、图例、潮位基准、坐标参考四类配套图件始终
对回同一个已发布版次。

### 领域规则

- **整版发布**：一个版次必须同时齐备四类配套图件，缺任一类拒绝发布，
  每个组件在发布时固化 SHA-256。
- **单包单版次**：一个图包内每个海区只绑定一个已发布版次，组件哈希随
  `manifest.json` 固化，从结构上杜绝「新边界配旧图例」。
- **授权边界**：图包范围线必须整体落在当趟航次已确认的授权边界内，
  越界版次不纳入包并在清单中给出原因（`OUT_OF_SCOPE` 等）。
- **缺图有因**：航次任务里缺少配套图件的海区写入 `missing_areas`，
  区分无发布版次、版次撤回、组件不齐、越界四种原因。
- **回执可追溯**：领用回执关联航次编号、边界授权与实际下载版次，
  并能反查到具体图包编号。
- **撤回与补发**：版次撤回会把引用它的有效回执标记为「已撤回」；
  补发图包后旧回执标记为「已补发」并指向新回执。重新打开出航清单
  即可核对补发/撤回影响和受限地段。

### 主要接口（前缀 `/api/chart-pack`）

| 接口 | 说明 |
| --- | --- |
| `POST /demo/seed` | 一键铺好东滩场景（授权 + 更正前 v1 / 更正后 v2） |
| `POST /publications` | 整版发布图件（四件套同版次） |
| `POST /publications/{id}/withdraw` | 撤回版次并标记受影响回执 |
| `POST /authorizations` | 确认航次边界授权（含受限地段说明） |
| `POST /packages` | 按航次打包，默认锁最新合规版次，可指定版次 |
| `POST /packages/reissue` | 按现行版次补发，旧回执置为已补发 |
| `GET /packages/{id}/download` | 下载 zip 单包 |
| `GET /voyages/{id}/departure-checklist` | 出航清单：版次变化、受限地段、回执链 |
| `POST /verify-local` | 服务端执行同一套离线核验逻辑 |

### 船上离线核验

`backend/scripts/verify_chartpack.py` 只依赖 Python 标准库，可在断网
电脑上直接运行，支持解压后的图包目录或 zip：

```bash
python3 scripts/verify_chartpack.py PKG-V501-XXXX.zip
```

输出实际领用版次、允许作业范围、受限地段、缺图海区与全部不一致问题；
退出码 0 为核验通过，1 为不通过（如组件哈希不符、范围越界、回执对不上），
2 为参数或读取错误。

### 测试

```bash
cd backend
python3 -m unittest discover -s tests -v
```
