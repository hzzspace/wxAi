import type { ThemeConfig } from 'antd';
import { theme as antdTheme } from 'antd';

export function buildTheme(mode: 'light' | 'dark'): ThemeConfig {
  const dark = mode === 'dark';
  return {
    algorithm: dark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      colorPrimary: '#3370ff',
      colorSuccess: '#00b42a',
      colorWarning: '#ff7d00',
      colorError: '#f53f3f',
      colorInfo: '#3370ff',
      borderRadius: 8,
      borderRadiusLG: 12,
      colorBgLayout: dark ? '#17171a' : '#f5f6f7',
      colorBgContainer: dark ? '#232324' : '#ffffff',
      colorText: dark ? '#f7f8fa' : '#1f2329',
      colorTextSecondary: dark ? '#c9cdd4' : '#4e5969',
      colorBorderSecondary: dark ? '#2e2e32' : '#ebedf0',
      fontSize: 14,
      controlHeight: 36,
      wireframe: false,
      fontFamily:
        "'PingFang SC','HarmonyOS Sans SC','Microsoft YaHei',Inter,-apple-system,system-ui,sans-serif",
    },
    components: {
      Layout: {
        headerBg: dark ? '#232324' : '#ffffff',
        siderBg: dark ? '#232324' : '#ffffff',
        bodyBg: dark ? '#17171a' : '#f5f6f7',
      },
      Table: {
        headerBg: dark ? '#1d1d20' : '#f7f8fa',
        rowHoverBg: dark ? '#2a2a2e' : '#f5f8ff',
        borderColor: dark ? '#2e2e32' : '#ebedf0',
      },
      Card: { paddingLG: 20 },
      Button: { primaryShadow: 'none' },
      Menu: {
        itemBg: 'transparent',
        itemSelectedBg: dark ? '#1c2b4d' : '#e8f0ff',
        itemSelectedColor: '#3370ff',
        itemHeight: 40,
      },
    },
  };
}
