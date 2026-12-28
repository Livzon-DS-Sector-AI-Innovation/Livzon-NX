import type { ThemeConfig } from 'antd'
import { theme } from 'antd'
import type { ColorMode } from './appearance'

/**
 * Ant Design 主题配置
 * 基于 DESIGN.md 的 Notion 风格设计系统
 */
export const antdTheme: ThemeConfig = {
  token: {
    // 主色调 - 柔紫
    colorPrimary: '#7450a3',
    colorPrimaryBg: '#f0eafb',
    colorPrimaryBgHover: '#e9e0f7',
    colorPrimaryBorder: '#d8c5ee',
    colorPrimaryBorderHover: '#ad93d1',
    colorPrimaryHover: '#85619e',
    colorPrimaryActive: '#694493',
    colorPrimaryTextHover: '#85619e',
    colorPrimaryText: '#7450a3',
    colorPrimaryTextActive: '#694493',

    // 成功色
    colorSuccess: '#1aae39',
    colorSuccessBg: '#e6f7e6',
    colorSuccessBorder: '#b7eb8f',

    // 警告色
    colorWarning: '#dd5b00',
    colorWarningBg: '#fff7e6',
    colorWarningBorder: '#ffd591',

    // 错误色
    colorError: '#e03131',
    colorErrorBg: '#fff1f0',
    colorErrorBorder: '#ffa8a8',

    // 文本颜色
    colorText: '#292632',
    colorTextSecondary: '#514b5e',
    colorTextTertiary: '#686172',
    colorTextQuaternary: '#9b91aa',

    // 背景色
    colorBgContainer: '#ffffff',
    colorBgElevated: '#ffffff',
    colorBgLayout: '#f4f3f1',
    colorBgSpotlight: '#f4f3f1',

    // 边框
    colorBorder: '#dfdfe6',
    colorBorderSecondary: '#e9e7ef',

    // 字体 - 柔和圆润的中文无衬线字体栈，与全局 --font-ui 保持一致
    fontFamily: 'var(--font-ui)',

    // 圆角 - 符合 DESIGN.md
    borderRadius: 8,        // rounded.md
    borderRadiusLG: 12,     // rounded.lg
    borderRadiusSM: 6,      // rounded.sm
    borderRadiusXS: 4,      // rounded.xs

    // 控件高度
    controlHeight: 44,      // text-input 高度
    controlHeightLG: 48,
    controlHeightSM: 36,

    // 字体大小
    fontSize: 14,
    fontSizeLG: 16,
    fontSizeSM: 12,
    fontSizeXL: 20,

    // 行高
    lineHeight: 1.5,
    lineHeightLG: 1.5,
    lineHeightSM: 1.4,

    // 间距
    marginXS: 8,
    marginSM: 12,
    marginMD: 16,
    marginLG: 20,
    marginXL: 24,

    paddingXS: 8,
    paddingSM: 12,
    paddingMD: 16,
    paddingLG: 20,
    paddingXL: 24,

    // 阴影
    boxShadow: '0 1px 2px 0 rgba(15, 15, 15, 0.04)',
    boxShadowSecondary: '0 4px 12px 0 rgba(15, 15, 15, 0.08)',

    // 链接色
    colorLink: '#0075de',
    colorLinkHover: '#40a9ff',
  },
  components: {
    // 页面提示统一采用浅色、无描边提示条；语义背景和图标沿用 Ant Design。
    Alert: {
      borderRadiusLG: 12,
      defaultPadding: '16px 20px',
      withDescriptionPadding: '16px 20px',
      withDescriptionIconSize: 24,
      colorInfoBorder: 'transparent',
      colorSuccessBorder: 'transparent',
      colorWarningBorder: 'transparent',
      colorErrorBorder: 'transparent',
    },
    // 按钮组件
    Button: {
      borderRadius: 8,
      controlHeight: 44,
      paddingContentHorizontal: 18,
      fontWeight: 500,
    },

    // 输入框组件
    Input: {
      borderRadius: 8,
      controlHeight: 44,
      paddingInline: 12,
    },

    // 选择器组件
    Select: {
      borderRadius: 8,
      controlHeight: 44,
    },

    // 日期选择器
    DatePicker: {
      borderRadius: 8,
      controlHeight: 44,
    },

    // 表格组件
    Table: {
      borderRadius: 8,
      headerBg: '#ffffff',
      headerColor: '#514b5e',
      headerSortActiveBg: '#f4f3f1',
      rowHoverBg: '#f3eefb',
      borderColor: '#e9e7ef',
      cellPaddingInline: 12,
      cellPaddingBlock: 4,
      headerBorderRadius: 0,
    },

    // 卡片组件
    Card: {
      borderRadiusLG: 12,
      paddingLG: 20,
    },

    // 抽屉组件
    Drawer: {
      borderRadius: 12,
    },

    // 标签页组件
    Tabs: {
      borderRadius: 8,
      itemColor: '#686172',
      itemSelectedColor: '#292632',
      itemHoverColor: '#292632',
      inkBarColor: '#292632',
    },

    // 标签组件
    Tag: {
      borderRadiusSM: 4,
    },

    // 树组件
    Tree: {
      borderRadius: 6,
    },

    // 分页组件
    Pagination: {
      borderRadius: 8,
    },

    // 模态框
    Modal: {
      borderRadiusLG: 12,
    },

    // 消息
    Message: {
      borderRadiusLG: 8,
    },

    // 统计数值
    Statistic: {
      titleFontSize: 14,
      contentFontSize: 28,
    },

    // 气泡提示 — 深色背景确保白色文字清晰可读，符合 DESIGN.md brand-navy 规范
    Tooltip: {
      colorBgSpotlight: '#0a1530',
      borderRadius: 6,
      paddingSM: 12,
      paddingXS: 8,
    },

    // 弹出层 — 与 Tooltip 保持一致的深色风格
    Popover: {
      colorBgSpotlight: '#0a1530',
    },
  },
}

// Keep sizes and spacing; let Ant Design derive semantic colors for dark surfaces.
const darkToken = Object.fromEntries(Object.entries(antdTheme.token ?? {}).filter(([key]) => !key.startsWith('color')))
// Ant Design darkens the seed a second time. The prototype already supplies a dark-mode foreground.
const preservePrimary: typeof theme.darkAlgorithm = (seed, derived) => ({
  ...(derived ?? theme.darkAlgorithm(seed)),
  colorPrimary: seed.colorPrimary,
})

const darkTheme: ThemeConfig = {
  algorithm: [theme.darkAlgorithm, preservePrimary],
  ...antdTheme,
  token: {
    ...darkToken,
    colorPrimary: '#c8adf4',
    colorPrimaryHover: '#e6d1ff',
    colorPrimaryActive: '#ad91db',
    colorPrimaryBg: '#393044',
    colorPrimaryBgHover: '#40354f',
    colorPrimaryBorder: '#60556b',
    colorPrimaryText: '#c8adf4',
    colorInfo: '#69b1ff',
    colorSuccess: '#73d58b',
    colorWarning: '#ffb56b',
    colorError: '#ff8585',
    colorLink: '#91caff',
    colorBgLayout: '#1b1a1e',
    colorBgContainer: '#26252a',
    colorBgElevated: '#2d2c32',
    colorText: '#f4f2f7',
    colorTextSecondary: '#ccc9d2',
    colorTextTertiary: '#aaa6b4',
    colorBorder: '#414046',
    colorBorderSecondary: '#38373d',
    boxShadow: '0 1px 2px rgba(0, 0, 0, 0.2)',
    boxShadowSecondary: '0 4px 16px rgba(0, 0, 0, 0.35)',
  },
  components: {
    ...antdTheme.components,
    Button: {
      ...antdTheme.components?.Button,
      colorPrimary: '#c4acf2', colorPrimaryHover: '#e6d1ff', colorPrimaryActive: '#ad91db',
      primaryColor: '#261937',
    },
    Table: {
      ...antdTheme.components?.Table,
      headerBg: '#26252a', headerColor: '#ccc9d2',
      headerSortActiveBg: '#302e35', rowHoverBg: '#3d3b44', borderColor: '#38373d',
    },
    Tabs: {
      ...antdTheme.components?.Tabs,
      itemColor: '#aaa6b4', itemSelectedColor: '#f4f2f7', itemHoverColor: '#f4f2f7', inkBarColor: '#f4f2f7',
    },
  },
}

export function getAntdTheme(mode: ColorMode): ThemeConfig {
  return mode === 'dark' ? darkTheme : antdTheme
}
