import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Breadcrumb, Button, Drawer, Grid, Menu } from 'antd';
import { ApartmentOutlined, BookOutlined, CloseOutlined, ControlOutlined, DesktopOutlined, HomeOutlined, MenuFoldOutlined, MenuUnfoldOutlined, SettingOutlined } from '@ant-design/icons';
import { messages as t } from '../shared/messages';
import { openPage, openSearch, useRoute } from './route';

const sections = [
  { name: '知识中心', icon: <BookOutlined /> },
  { name: 'AI 配置', icon: <ControlOutlined /> },
  { name: '系统管理', icon: <SettingOutlined /> },
  { name: '系统监控', icon: <DesktopOutlined /> },
];
export const routes = [
  { key: 'home', label: '首页', group: '', capability: '' },
  { key: 'knowledge', label: '知识库管理', group: '知识中心', capability: 'knowledge.read' },
  { key: 'files', label: '文档管理', group: '知识中心', capability: 'knowledge.read' },
  { key: 'jobs', label: '处理任务', group: '知识中心', capability: 'knowledge.read' },
  { key: 'search', label: '检索测试', group: '知识中心', capability: 'knowledge.read' },
  { key: 'questions', label: '知识问答', group: '知识中心', capability: 'knowledge.read' },
  { key: 'models', label: '模型提供商', group: 'AI 配置', capability: 'models.manage' },
  { key: 'users', label: '用户管理', group: '系统管理', capability: 'users.manage' },
  { key: 'groups', label: '用户组管理', group: '系统管理', capability: 'groups.manage' },
  { key: 'request-logs', label: '请求日志', group: '系统监控', capability: 'request_logs.read' },
];
export function PlatformShell({ capabilities, account, children }: { capabilities: string[]; account: ReactNode; children: ReactNode }) {
  const { view, kb, createLibrary, editDocument, settings } = useRoute();
  const allowed = routes.filter(r => !r.capability || capabilities.includes(r.capability));
  const active = allowed.find(r => r.key === view);
  const desktop = Grid.useBreakpoint().md;
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [expanded, setExpanded] = useState<string[]>([active?.group || sections[0].name]);
  const [tabs, setTabs] = useState(['home']);
  const addresses = useRef(new Map<string, string>());
  const search = window.location.search;
  useEffect(() => {
    if (!active) return;
    addresses.current.set(active.key, search);
    setTabs(previous => previous.includes(active.key) ? previous : [...previous, active.key]);
    document.title = active.label + ' · ' + t.brand;
  }, [active, search]);
  useEffect(() => {
    if (active?.group) setExpanded(previous => [...new Set([...previous, active.group])]);
  }, [active?.group]);
  const go = (key: string, restoreAddress = true) => {
    const address = restoreAddress ? addresses.current.get(key) : undefined;
    if (address !== undefined) openSearch(address); else openPage(key);
    setDrawer(false);
  };
  const openTabs = tabs.filter(key => allowed.some(r => r.key === key));
  const menu = <Menu theme="dark" mode="inline" selectedKeys={[view]}
    inlineCollapsed={!!desktop && collapsed} openKeys={desktop && collapsed ? undefined : expanded}
    onOpenChange={setExpanded} onClick={({ key }) => go(key, key !== 'files')} items={[
      { key: 'home', label: '首页', icon: <HomeOutlined /> },
      ...sections.flatMap(s => {
        const children = allowed.filter(r => r.group === s.name).map(({ key, label }) => ({ key, label }));
        return children.length ? [{ key: s.name, label: s.name, icon: s.icon, children }] : [];
      }),
    ]} />;
  if (view === 'knowledge' && createLibrary && !kb && capabilities.includes('knowledge.create')) {
    return <main className="create-workspace">{children}</main>;
  }
  return <div className={'workspace signed-in' + (view === 'files' && editDocument && !settings ? ' editing-document' : '') + (collapsed ? ' collapsed' : '')}>
    {desktop ? <aside className="side-navigation"><div className="side-brand"><ApartmentOutlined />{!collapsed && t.brand}</div>{menu}</aside> :
      <Drawer placement="left" width={240} title={t.brand} open={drawer} onClose={() => setDrawer(false)}
        styles={{ body: { background: '#1b2030', padding: 0 } }}>{menu}</Drawer>}
    <div className={'workspace-body' + (active?.key === 'questions' ? ' questions-screen' : '')}>
      <header className="topbar"><div className="breadcrumbs">
        <Button type="text" aria-label={desktop && !collapsed ? '折叠菜单' : '展开菜单'}
          onClick={() => desktop ? setCollapsed(v => !v) : setDrawer(v => !v)}
          icon={desktop && !collapsed ? <MenuFoldOutlined /> : <MenuUnfoldOutlined />} />
        <Breadcrumb items={[{ title: <button className="crumb-home" onClick={() => go('home')}>首页</button> },
          ...(active?.group ? [{ title: active.group }, { title: active.label }] : [])]} />
      </div>{account}</header>
      <nav className="platform-tabs" aria-label="已打开页面">{openTabs.map(key => {
        const label = routes.find(r => r.key === key)!.label;
        return <div key={key} className={key === view ? 'current' : ''}>
          <button aria-current={key === view ? 'page' : undefined} onClick={() => go(key)}>{label}</button>
          {key !== 'home' && <button aria-label={'关闭' + label} onClick={() => {
            const next = openTabs.filter(k => k !== key);
            if (key === view) go(next[Math.max(0, openTabs.indexOf(key) - 1)]);
            addresses.current.delete(key); setTabs(next);
          }}><CloseOutlined /></button>}
        </div>;
      })}</nav>
      <main><section>{children}</section></main>
    </div>
  </div>;
}
