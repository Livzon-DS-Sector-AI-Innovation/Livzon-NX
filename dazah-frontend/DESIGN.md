# Dazah 前端设计开发规范

本规范适用于工厂工作台、登录入口和平台公共组件。开发前先确认用户要完成的任务、可访问的数据和操作后果。交接班时，使用者应能直接找到当前记录、异常、责任人和下一步操作。

**玻璃效果用于识别导航位置和临时操作层。业务数据使用稳定、清晰的底色。** 当动效、装饰或空间不足影响核对记录时，优先保留字段、单位、状态、风险和操作入口。

按本次需求选择相关章节。下文描述现有设计及扩展方式，不授权新增功能、提示框、统计卡或导航层级，也不要求批量改写未触达的历史页面。工程边界、数据契约、权限及验证命令遵循 [前端开发规范](AGENTS.md)。

## 1. 先确定组件归属

| 要修改的内容 | 复用入口 | 实现边界 |
| --- | --- | --- |
| 整体布局、滚动区域、移动菜单 | [AppShell](src/components/layout/AppShell.tsx)、[Glass.module.css](src/components/layout/Glass.module.css) | 页面只提供业务内容，不重复绘制顶栏、侧栏或面包屑 |
| 模块、页面入口和页内定位 | [菜单配置](src/lib/menu-config.ts)、[TopNav](src/components/layout/TopNav.tsx)、[Sidebar](src/components/layout/Sidebar.tsx)、[PageNavigation](src/components/layout/PageNavigation.tsx) | 复用授权后的菜单、稳定标识和真实路由 |
| 工作夹、搜索和最近访问 | [WorkFolderProvider](src/components/layout/WorkFolderProvider.tsx)、[WorkFolderRail](src/components/layout/WorkFolderRail.tsx)、[WorkFolderPanels](src/components/layout/WorkFolderPanels.tsx) | 状态由公共组件维护，业务页不复制收藏或历史 |
| 用户栏、系统设置 | [NavigationProfile](src/components/layout/NavigationProfile.tsx)、[SystemSettings](src/components/layout/SystemSettings.tsx)、[NavigationDialog](src/components/layout/NavigationDialog.tsx) | 用户栏内展开账号操作，系统设置复用弹窗样式 |
| 业务台账、表单、审批、报表 | 所属模块组件、[共享组件](src/components/shared)、[Ant Design 主题](src/lib/antd-theme.ts) | 页面局部差异使用 CSS Modules，公共组件变更先核对调用方 |

## 2. 配色、层次与尺寸

### 外观切换

浅色、深色、跟随系统共用 [appearance](src/lib/appearance.ts)、[useAppearance](src/lib/useAppearance.ts) 和 [AntdProvider](src/components/AntdProvider.tsx)。跟随系统是偏好选项，最终渲染使用解析后的 `resolved` 和根元素的 `data-theme`。切换后当前页、已打开的弹窗、下拉菜单和图表应即时更新，保留草稿、筛选和滚动位置。

CSS 读取 [globals.css](src/app/globals.css) 的语义变量。需要在 React 中取得组件颜色时使用 `theme.useToken()`。下表供视觉比对，业务代码引用变量。调整公共配色时同步核对 Ant Design 派生色、系统设置色板和浏览器最终计算值。

| 用途 | 变量 | 浅色 | 深色 |
| --- | --- | --- | --- |
| 柔紫，当前导航、焦点和强调 | `--color-primary` | `#7450A3` | `#C8ADF4` |
| 琥珀，已收藏书签、工作夹计数 | `--color-bookmark` | `#8B540D` | `#F2C27E` |
| 珊瑚，待处理提醒 | `--color-pending` | `#A34856` | `#F0A5A2` |
| 中性灰，工作区底色 | `--color-surface` | `#F4F3F1` | `#1B1A1E` |
| 内容面，表格与表单 | `--color-canvas` | `#FFFFFF` | `#26252A` |
| 正文 | `--color-ink` | `#292632` | `#F4F2F7` |
| 次级文字 | `--color-slate` | `#514B5E` | `#CCC9D2` |

- 选中项使用柔紫底板、清晰文字和选中语义。玻璃上的标题、图标和边缘使用所在容器的 `--fg-*` 变量。未选中模块可沿用暖棕、薄荷、梅紫、玫瑰色图标，不能以颜色代替模块名。
- 主按钮成对使用主题提供的填充色和前景色，尤其检查深色模式浅紫按钮上的深色文字。成功、警告、错误沿用业务语义色，待处理提醒不等同于失败。状态必须有可读文字，必要时辅以图标。
- 透明面只用于公共导航、既有玻璃浮层及登录卡片。台账行、输入区、审批意见、风险确认和密集图表保持足够遮蔽度。避免多层模糊叠加导致文字重影。浮层挂载到页面根节点时，不依赖侧栏内部才有的变量。

### 排版与空间

沿用 `--font-ui` 和主题字号。正文、表单与表格以 14px 为基准，辅助信息 12px，分组标题 16px，页面标题通常 20px。使用字重、留白和对齐区分层级。保留必要中文字段名、计量单位和时间精度。

常规控件使用主题默认高度 44px，紧凑和大尺寸分别为 36px、48px。导航紧凑按钮按公共组件规格。间距从 4、8、12、16、20、24px 中按层级选择，控件和卡片优先使用已有圆角变量。避免每个字段单独套卡片，或用大面积空白挤出台账首屏。

## 3. 导航与工作夹

### 桌面布局

- 业务侧栏与系统设置共用 [NavigationMenu](src/components/layout/NavigationMenu.tsx)。调用方传入授权后的菜单、展开项、选中项和可见的底板目标，组件统一渲染纵向底板、主菜单和可选的底部菜单。
- 顶栏、侧栏和工作夹用 [usePendingNavigation](src/components/layout/usePendingNavigation.ts) 管理等待状态。通过跳转确认后再标记目标，路由或查询参数变化、超时后清除。链接点击和装饰动效的偏好判断复用 [navigationInteraction](src/components/layout/navigationInteraction.ts)。
- 顶栏只承载已授权模块，单行排列，空间不足时横向滚动并确保当前项可见。单击模块恢复上次可访问页面，失效时回到该模块的授权入口。右键或触屏长按可打开快捷菜单，键盘支持方向键、Shift + F10 和 Esc。
- 工具栏集中放置历史前进后退、面包屑和页面搜索。外观切换统一放在系统设置中。Ctrl / ⌘ + K 打开授权页面搜索，方向键选择、Enter 打开、Esc 关闭。弹窗已接管键盘时不得触发底层快捷键。
- 左栏上方切换「模块菜单」与「工作夹」，中间内容独立滚动，下方保留最近访问、工作夹和账号操作。切换视图保留当前业务页。在工作夹中跨模块跳转后继续显示工作夹。
- 父项同时支持跳转和展开时，名称与展开箭头各有独立、可聚焦的点击区域。跳转中标记目标，避免布局跳动。路由完成后以实际页面为准，失败或取消时清除等待状态。区分悬停、键盘焦点、待跳转和当前页。
- 用户栏默认收起账号操作。箭头默认向右，点击头像时向右滑动，在用户栏左侧依次显现「返回登录页」和「退出登录」两个图标按钮，前者保留会话，后者结束会话。箭头滑动时同步顺时针旋转，到达右端时恰好向左。再次点击或按 Esc 时，箭头向左滑动并同步逆时针旋转，沿途收起两个图标，回到原位时恰好向右。模拟身份时隐藏这两个操作。智能助手和设置齿轮固定在右侧。侧栏折叠时，账号操作沿侧栏向上展开。所有登录用户均可打开系统设置，只有系统管理员可见「系统管理」入口。「反馈」位于系统设置的「操作说明」下方。系统管理复用[侧栏设置导航](src/components/settings/SettingsNavigation.tsx)，内容区不再增设第二栏。
- 保持现有功能范围。导航不提供同屏对照，用户栏不提供顶部模块数或返回生产管理概览。

### 工作夹操作

书签切换当前工作夹内的收藏状态。拖动页面到「工作夹」停留约 400ms 后展开，插入线表示落点，放到封面表示追加，Esc 取消。拖动不得误触页面跳转。通过封面切换或新建工作夹，通过整理入口排序、移除、重命名或删除。保留无需拖动的操作路径。

使用[工作夹数据逻辑](src/components/layout/workFolders.ts)校验收藏、最近访问和恢复目标。切换账号、模拟身份或授权变化后，按当前身份重新核对可见范围。收藏记录不授予页面访问权，移除收藏不删除业务记录。

### 窄屏与滚动

- 工作台宽度不超过 700px 时使用移动菜单抽屉。菜单按钮为 55 × 32px，宽度不超过 380px 时收窄至 51px。使用 8px 圆角、17px 线性图标、12px 文字和 4px 间距，复用玻璃按钮渐变与阴影。
- 标题空间不足时优先保留当前页，长标题省略并保留完整可访问名称。菜单、搜索、主题和更多工具不得互相遮挡。复杂表格在自身容器内横向滚动，页面整体不产生横向溢出。
- 模块菜单、设置导航和工作夹列表使用原生滚动容器。轨道透明，滑块随主题变色，悬停或键盘焦点进入时加深。支持自定义滚动条的浏览器隐藏箭头，保留 8px 拖动区域与 4px 可见滑块。其他浏览器回退到细滚动条。保留触摸、滚轮和键盘滚动。

## 4. 玻璃材质与动效

动效服务于定位和操作反馈。选中底板表示当前目标，鼠标柔光表示指针所在位置，两者独立。移开鼠标后仍能明确辨认当前项。

| 场景 | 实现要求 |
| --- | --- |
| 选中底板 | 复用 [NavigationGlass](src/components/layout/NavigationGlass.tsx) 和 [NavigationGlassMotion](src/components/layout/NavigationGlassMotion.ts)。按起止项中心距离和尺寸决定时长，横向约 140–400ms，纵向约 130–370ms。连续切换从当前位置衔接，文字和点击区域保持稳定 |
| 顶部、侧栏反光 | 复用 [useReflection](src/components/layout/useReflection.ts)。每个面板只显示以鼠标为中心的局部径向柔光。中心按最新坐标定位，方向、速度和加速度只调节形状与亮度。快速折返、按住移动和跨菜单时保持跟随，停下恢复圆形，离开范围淡出。禁止固定光带和上下双边反射 |
| 弹窗 | 进入和退出使用短促淡入、缩放或既有过渡。标题、关闭和主要操作不随装饰层位移。反馈和智能助手窗口保持静态磨砂玻璃，不挂载跟随反光 |
| 登录与进入工作台 | 沿用 [AuthLayout](src/components/auth/AuthLayout.tsx) 的昼夜背景、身份认证卡片和[进入工作台过渡](src/components/auth/WorkspaceEntryTransition.tsx)。认证、异常恢复和键盘操作不能依赖动画结束。切换主题或取消过渡后不残留遮挡层 |

装饰层设为 `aria-hidden` 和 `pointer-events: none`。高频指针事件按帧合并，优先更新 `transform` 与 `opacity`，禁止逐帧更新整棵 React 组件树。静止后停止请求帧，失焦、页面隐藏、卸载时清理监听与动画。触屏不模拟鼠标光晕。尊重 `prefers-reduced-motion` 和强制颜色模式，去掉非必要动效，用静态选中、边界和焦点保持辨识度。

## 5. 弹窗与任务入口

| 入口 | 表现与交互 |
| --- | --- |
| 系统设置 | 复用居中玻璃菜单，默认宽 444px。标题区左侧放图标或轻量返回键，右侧关闭。进入操作说明等子层后，返回恢复上一级。 |
| [反馈](src/components/layout/FeedbackEntry.tsx) | 主窗居中，宽 760px，详情宽 640px。普通用户使用提交反馈和我的反馈，系统管理员使用收件箱。保留筛选、截图预览和失败后的输入。关闭详情回到列表，避免同时关闭两层 |
| [智能助手](src/components/agent/AgentFloatingAssistant.tsx) | 默认居中，最大 1200 × 760px，按视口和软键盘可用高度收缩。窗口控制仅保留收起，不提供停靠、调宽、放大、还原或全屏按钮。重开保留当前对话和草稿。共享当前页遵循授权及隐私标记 |
| 业务表单与确认 | 根据任务复用已有页面、Modal 或 Drawer。短任务可居中完成，需要持续查看原记录时保留上下文。避免为了统一材质把所有业务编辑器改成玻璃弹窗 |

浮层必须有清晰标题、可访问名称和明确的退出路径。打开时焦点进入当前层，Tab 在模态层内循环，Esc 优先处理最内层，关闭后恢复合理焦点。长内容在弹窗内部滚动。未保存编辑和不可逆操作不得因误触遮罩而静默丢失或执行。上述尺寸为对应组件的桌面基准，小屏优先保证内容可读、控件可达。

## 6. 业务页面与数据安全

### 导航与列表

按「页面名称与关键状态 → 筛选与主要操作 → 记录与分页」组织独立台账。首屏优先显示标识、批次、状态、时间、责任人和操作。数值按列对齐，单位、精度及口径明确。次要操作可收进更多菜单，关键异常原因和处置入口不能只在悬停时出现。

- 区分输入中的条件和已提交查询。独立列表通过 [list-url-state](src/lib/list-url-state.ts) 的 `updateListUrl` 更新筛选、排序和分页。变更筛选时重置页码，进入详情用 `detailHrefWithReturnTo`，返回用 `getSafeListReturnHref` 校验来源。无效时回到授权列表。禁止把敏感字段写进 URL。
- 多表工作区分别确定各表状态范围。固定列、滚动条和分页不能覆盖操作。批量操作明确选中数量及跨页范围，部分成功时保留失败项、原因和可重试范围。
- 加载时保持布局稳定。首次无数据、筛选无结果、加载失败、无权限分别提供对应状态。无权限不显示受限数据，有现成申请路径时提供入口。管理身份不自动授予业务数据权限。
- 图表优先使用 [ThemedEChart](src/components/shared/ThemedEChart.tsx)。图例、坐标、网格、单位和浮层适配双主题。用名称、数值或线型补充颜色编码。

### 页面标题和指标卡

- 已有标题与说明成对出现时，复用 [PageHeading](src/components/shared/PageHeading.tsx)。外部间距由页面控制，只有标题的页面无需补写说明。
- 图标、指标名和数值并排时，复用 [MetricCard](src/components/shared/MetricCard.tsx)。紧凑统计用 `compact`，常规统计用 `standard`，带强调色条的主指标用 `featured`。调用方负责数值精度、单位、状态和明细权限。有明细时传入 `onClick`，卡片渲染为按钮，内部不得再放交互控件。
- 带独立筛选器的卡片保留自身结构，悬停上移动效可单独复用 [DashboardCard.module.css](src/components/shared/DashboardCard.module.css) 的 `lift`。

### 业务列表、图表和附件

| 使用场景 | 公共入口 | 调用方保留的职责 |
| --- | --- | --- |
| 图表卡片 | [ChartCard](src/components/shared/ChartCard.tsx) | 无数据时不传 `option`，通过 `emptyProps` 指定空态。图表配置、尺寸、点击筛选和附加说明由模块决定 |
| 列表工具栏 | [ListToolbar、ListFilters、ListSearch](src/components/shared/ListToolbar.tsx) | 用 `onChange` 更新输入，按业务需要用 `onSearch` 提交。筛选、分页重置、URL 和操作权限仍由页面控制 |
| 人员列 | [PersonList](src/components/shared/PersonList.tsx) | 传入已授权的人员列表。只有姓名时用 `fallbackName`，需保留原始文本时用 `emptyText`，多人标签使用 `chips` |
| 附件预览 | [AttachmentPreviewDialog](src/components/shared/AttachmentPreviewDialog.tsx)、[DocumentPreview](src/components/shared/DocumentPreview.tsx) | 结构化内容使用弹窗外壳，Markdown、图片和 PDF 使用文档预览。调用方负责授权、加载、取消请求及释放对象 URL。飞书附件沿用 [FeishuAttachmentPreviewModal](src/components/shared/FeishuAttachmentPreviewModal.tsx) |
| 备注与行操作 | [RemarkField](src/components/shared/RemarkField.tsx)、[EditDeleteActions](src/components/shared/EditDeleteActions.tsx) | 标准备注绑定 `remark`，特殊校验保留在表单内。分别传入编辑和删除的禁用条件、删除确认文案和回调。详情、点检等操作作为子元素传入 |

### 表单与风险

字段保留可见标签及关联，必填、单位和校验信息靠近控件。提交时阻止重复操作并显示进度。失败后保留可安全恢复的输入，定位到需要修正的字段。写入结果不明时先引导核对记录，避免自动重提。错误使用统一中文提示，不暴露堆栈、上游正文或密钥。

删除、覆盖、审批、驳回、支付、同步、批量变更等高风险或不可逆操作必须二次确认。确认前直接展示对象、范围和实际后果，按钮使用「确认删除」「驳回申请」等具体动词。敏感信息默认脱敏。前端可见性、禁用态和确认框均不能代替服务端鉴权和业务校验。

### 统一提示框与提示条

用户没有主动明确要求新增时，不自行增加提示框、提示条或说明横幅。优先通过标题、字段标签、行内校验、状态和按钮表达任务。非关键补充信息可用键盘和触屏均可访问的 Tooltip，关键风险必须直接可见。

仅在用户明确要求新增或本次修改既有提示时，统一使用 [PlatformNotice](src/components/shared/PlatformNotice.tsx)。业务页面禁止直接使用 Ant Design Alert 或自制另一套提示条。

- 左侧使用语义图标，`title` 概括当前情况，`description` 承载完整说明，`action` 放已有的恢复操作。窄屏允许操作换行，避免挤掉正文。
- 默认显示「了解访问规则」，说明弹窗只读。复用已有规则弹窗时传 `onLearnRules`，回调不得写数据。与访问规则无关的纯数据提醒可用 `showRulesLink={false}` 关闭入口。
- 依据真实状态选择信息、成功、警告或错误外观。沿用主题浅底、语义图标和正文颜色，避免整块高饱和背景。

## 7. 开发与验收

先列明本次改动的入口、使用角色、复用组件和影响页面，再按下表选择检查项。只覆盖受影响路径。不得把组件测试结果当作浏览器视觉验证。

| 改动 | 最小核对场景 | 通过条件 |
| --- | --- | --- |
| 主题与公共样式 | 浅色、深色、跟随系统；检查正常、悬停、选中、禁用、焦点 | 页面与浮层同时更新，文字可辨，当前操作与输入保留 |
| 导航与工作夹 | 普通用户和系统管理员；展开、折叠、跨模块、返回、搜索和取消拖动 | 路径与选中项一致，无越权入口，助手补位，滚动与点击不冲突 |
| 动效 | 鼠标慢移、快速折返、按住移动、离开；触屏、减少动态效果 | 高光跟随，无双边残影，停下无持续重绘，关闭动画仍可完成操作 |
| 移动布局 | 按影响选取 320、375、390px，检查 700/701px 切换及桌面宽度 | 操作互不遮挡，标题可截断，软键盘不盖住输入和提交，表格不撑宽整页 |
| 弹窗与表单 | 键盘进出、二级返回、保存失败、重开、危险确认 | 焦点可恢复，草稿按约定保留，无重复写入 |
| 业务数据 | 有数据、无结果、失败、无权限及适用的部分成功 | 状态明确，查询可恢复，错误和风险可处理 |

逻辑、权限和状态变化补充就近 Vitest 测试。浏览器中验证实际尺寸、颜色、滚动、遮挡、键盘和触屏操作。涉及关键跨页流程时按 [AGENTS.md](AGENTS.md) 增加定向 E2E。交付记录列出验证命令、实际覆盖范围、模拟数据使用情况、未验证项及风险。截图使用脱敏或模拟数据。
