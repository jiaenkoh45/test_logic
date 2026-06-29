/**
 * B2B 系统组件库 (统一维护文件)
 * 该文件通过 Web Components 技术定义了全局通用的 侧边栏 和 顶部导航栏。
 * 
 * 更改此文件将自动同步到所有引用了该文件的页面。
 */

(() => {
class B2BSidebar extends HTMLElement {
    constructor() {
        super();
        this._permissionsSyncAbort = null;
        this._layoutReady = false;
        this._navEl = null;
        this._logoutContainerEl = null;
    }

    connectedCallback() {
        this.style.display = 'block';
        this.style.height = '100%';

        // 后台登录状态过期检查（用于未勾选“记住我”的临时登录）
        // 说明：sessionStorage 在新标签页不共享，打开新标签页会被误判为未登录；
        // 因此 login.html 会把登录态写到 localStorage，并在临时登录时写入 admin_session_expires_at。
        try {
            const expiresAtRaw = localStorage.getItem('admin_session_expires_at');
            if (expiresAtRaw) {
                const expiresAt = Number(expiresAtRaw);
                if (!Number.isNaN(expiresAt) && Date.now() > expiresAt) {
                    localStorage.removeItem('admin_isLoggedIn');
                    localStorage.removeItem('admin_username');
                    localStorage.removeItem('admin_permissions');
                    localStorage.removeItem('admin_session_expires_at');
                }
            }
        } catch (e) {
            // ignore
        }

        const username = localStorage.getItem('admin_username') || sessionStorage.getItem('admin_username') || '';
        const permissions = localStorage.getItem('admin_permissions') || sessionStorage.getItem('admin_permissions') || '';

        this._ensureLayout();
        this._renderNav(username, permissions);
        this.setActiveNavItem();
        this._syncPermissions(username, permissions);
    }

    disconnectedCallback() {
        if (this._permissionsSyncAbort) {
            this._permissionsSyncAbort.abort();
            this._permissionsSyncAbort = null;
        }
    }

    _ensureLayout() {
        if (this._layoutReady) return;

        this.innerHTML = `
        <aside class="hidden lg:flex flex-col w-64 bg-slate-900 text-slate-300 flex-shrink-0 transition-all duration-300 border-r border-slate-800 h-full">
            <div class="h-16 flex items-center justify-center border-b border-slate-800 px-6">
                <span class="text-xl font-bold tracking-tight text-white">B2B 后台系统</span>
            </div>

            <nav id="b2bSidebarNav" class="flex-1 overflow-y-auto py-6 px-3 space-y-1"></nav>

            <div id="b2bSidebarLogoutContainer" class="p-4 border-t border-slate-800">
                <button id="logoutBtnComponent" class="flex items-center w-full px-4 py-2.5 text-sm font-medium text-slate-400 hover:text-white hover:bg-red-500/10 rounded-lg transition-all duration-200 group">
                    <svg class="w-5 h-5 mr-3 opacity-70 group-hover:text-red-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"></path></svg>
                    退出系统
                </button>
            </div>
        </aside>
        `;

        this._navEl = this.querySelector('#b2bSidebarNav');
        this._logoutContainerEl = this.querySelector('#b2bSidebarLogoutContainer');
        this._layoutReady = true;
    }

    _renderNav(username, permissions) {
        if (!this._navEl) return;

        const isLoggedIn = Boolean(username);
        const isAdmin = username === 'xiaofei' || username === 'xiaofei.office@gmail.com';
        const permissionList = (permissions || '').split(',').filter(p => p);

        const navItems = [
            { id: 'dashboard', href: '/dashboard.html', icon: 'M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h3m-6 0a1 1 0 001-1v-4a1 1 0 00-1-1h-2a1 1 0 00-1 1v4a1 1 0 001 1m-6 0h6', label: '仪表盘' },
            { id: 'package', href: '/package.html', icon: 'M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z M6 6h.008v.008H6V6Z', label: '营销中心' },
            { id: 'products', href: '/products.html', icon: 'M20 7l-8-4-8 4m16 0l-8 4m8-4v10l-8 4m0-10L4 11m8 4v10M4 11v10l8 4', label: '商品中心' },
            { id: 'brands', href: '/brands.html', icon: 'M5 7h14M5 12h14M5 17h9', label: '品牌管理' },
            { id: 'accounts', href: '/customer/accounts.html', icon: 'M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z', label: '注册账户' },
            { id: 'orders', href: '/order.html', icon: 'M16 11V7a4 4 0 00-8 0v4M5 11h14l1 10H4l1-10z', label: '订单管理' },
            { id: 'payments', href: '/payments.html', icon: 'M17 9V7a4 4 0 10-8 0v2m-2 4h12a2 2 0 012 2v5a2 2 0 01-2 2H7a2 2 0 01-2-2v-5a2 2 0 012-2z', label: '收款管理' },
            { id: 'customers', href: '/customers.html', icon: 'M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197M13 7a4 4 0 11-8 0 4 4 0 018 0z', label: '顾客列表' },
            { id: 'settings', href: '/settings.html', icon: 'M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z', label: '系统设置' }
        ];

        const shouldShowSkeleton = isLoggedIn && !isAdmin && permissionList.length === 0;

        if (shouldShowSkeleton) {
            this._navEl.innerHTML = `
                <div class="px-4 py-3 rounded-lg bg-white/5 animate-pulse"></div>
                <div class="px-4 py-3 rounded-lg bg-white/5 animate-pulse"></div>
                <div class="px-4 py-3 rounded-lg bg-white/5 animate-pulse"></div>
                <div class="px-4 py-3 rounded-lg bg-white/5 animate-pulse"></div>
                <div class="px-4 py-3 rounded-lg bg-white/5 animate-pulse"></div>
            `;
        } else {
            const filteredItems = isAdmin ? navItems : navItems.filter(item => permissionList.includes(item.id));
            this._navEl.innerHTML = filteredItems.map(item => `
                <a href="${item.href}" class="nav-item flex items-center px-4 py-3 text-sm font-medium rounded-lg transition-all duration-200 hover:bg-white/5 hover:text-white">
                    <svg class="w-5 h-5 mr-3 opacity-70" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="${item.icon}"></path></svg>
                    ${item.label}
                </a>
            `).join('');
        }

        if (this._logoutContainerEl) {
            if (isLoggedIn) {
                this._logoutContainerEl.classList.remove('hidden');
                this.initLogout();
            } else {
                this._logoutContainerEl.classList.add('hidden');
            }
        }
    }

    async _syncPermissions(username, currentPermissions) {
        if (!username) return;

        if (this._permissionsSyncAbort) {
            this._permissionsSyncAbort.abort();
        }
        this._permissionsSyncAbort = new AbortController();

        try {
            const res = await fetch(`/api/user/permissions?username=${encodeURIComponent(username)}`, {
                signal: this._permissionsSyncAbort.signal
            });
            if (!res.ok) return;

            const data = await res.json();
            const nextPermissions = data.permissions || '';
            if (nextPermissions !== (currentPermissions || '')) {
                if (localStorage.getItem('admin_username')) {
                    localStorage.setItem('admin_permissions', nextPermissions);
                } else if (sessionStorage.getItem('admin_username')) {
                    sessionStorage.setItem('admin_permissions', nextPermissions);
                }
                if (this.isConnected) {
                    this._renderNav(username, nextPermissions);
                    this.setActiveNavItem();
                }
            }
        } catch (e) {
            if (e?.name !== 'AbortError') {
                console.error("Sync permissions failed:", e);
            }
        }
    }

    // 设置当前激活的导航项样式
    setActiveNavItem() {
        const pathname = window.location.pathname;
        const currentPage = pathname.split('/').pop() || 'dashboard.html';
        const navItems = this.querySelectorAll('.nav-item');
        navItems.forEach(item => {
            const href = item.getAttribute('href');
            // 清除之前的激活状态
            item.classList.remove('bg-blue-600', 'text-white', 'shadow-lg', 'shadow-blue-600/20');
            item.classList.add('hover:bg-white/5', 'text-slate-300');
            const svg = item.querySelector('svg');
            if (svg) svg.classList.add('opacity-70');

            if (href === currentPage || href === pathname || (href !== '#' && pathname.includes(href))) {
                item.classList.remove('hover:bg-white/5', 'text-slate-300');
                item.classList.add('bg-blue-600', 'text-white', 'shadow-lg', 'shadow-blue-600/20');
                // 激活图标不透明
                if (svg) svg.classList.remove('opacity-70');
            }
        });
    }

    // 初始化退出登录逻辑
    initLogout() {
        const btn = this.querySelector('#logoutBtnComponent');
        if (btn) {
            if (btn.dataset.bound === '1') return;
            btn.dataset.bound = '1';
            btn.addEventListener('click', async () => {
                const confirmed = await window.CustomConfirm.show(
                    '确认退出',
                    '您确定要退出系统吗？',
                    '确认退出',
                    'primary'
                );
                
                if (confirmed) {
                    localStorage.removeItem('admin_isLoggedIn');
                    localStorage.removeItem('admin_username');
                    localStorage.removeItem('admin_permissions');
                    localStorage.removeItem('admin_session_expires_at');
                    sessionStorage.removeItem('admin_isLoggedIn');
                    sessionStorage.removeItem('admin_username');
                    sessionStorage.removeItem('admin_permissions');
                    window.location.href = '/login.html';
                }
            });
        }
    }
}

class B2BHeader extends HTMLElement {
    connectedCallback() {
        const title = this.getAttribute('title') || '';
        const username = localStorage.getItem('admin_username') || sessionStorage.getItem('admin_username') || '未登录';
        const userInitial = username.charAt(0).toUpperCase();

        this.innerHTML = `
        <header class="h-16 bg-white border-b border-slate-200 flex items-center justify-between px-8 flex-shrink-0 shadow-sm z-10">
            <div class="flex items-center space-x-6">
                <button class="text-slate-400 hover:text-slate-600 focus:outline-none lg:hidden transition-colors">
                    <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 12h16M4 18h16"></path></svg>
                </button>
                <div class="flex items-center">
                    <span class="text-slate-400 mr-2 font-medium">/</span>
                    <h1 class="text-xl font-bold text-slate-800 tracking-tight">${title}</h1>
                </div>
            </div>

            <div class="flex items-center space-x-6">
                <button class="relative text-slate-400 hover:text-slate-600 focus:outline-none transition-colors p-2 hover:bg-slate-50 rounded-full">
                    <span class="absolute top-2 right-2 block h-2 w-2 rounded-full bg-red-500 ring-2 ring-white"></span>
                    <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 01-6 0v-1m6 0H9"></path></svg>
                </button>

                <div class="h-8 w-px bg-slate-200 mx-1"></div>

                <div class="flex items-center space-x-3 cursor-pointer group p-1.5 pr-3 hover:bg-slate-50 rounded-full transition-all duration-200 border border-transparent hover:border-slate-100">
                    <div class="w-8 h-8 bg-gradient-to-tr from-slate-800 to-slate-700 text-white flex items-center justify-center rounded-full font-bold text-xs shadow-md">
                        ${userInitial}
                    </div>
                    <div class="hidden md:block">
                        <p class="text-sm font-bold text-slate-700 group-hover:text-blue-600 transition-colors leading-tight">${username}</p>
                    </div>
                    <svg class="w-4 h-4 text-slate-400 group-hover:text-slate-600 transition-colors" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7"></path></svg>
                </div>
            </div>
        </header>
        `;
    }
}

if (!customElements.get('b2b-sidebar')) {
    customElements.define('b2b-sidebar', B2BSidebar);
}
if (!customElements.get('b2b-header')) {
    customElements.define('b2b-header', B2BHeader);
}

if (!window.__b2bTurboLoadListenerAdded) {
    window.__b2bTurboLoadListenerAdded = true;
    document.addEventListener('turbo:load', () => {
        document.querySelectorAll('b2b-sidebar').forEach((el) => {
            if (typeof el.setActiveNavItem === 'function') {
                el.setActiveNavItem();
            }
        });
    });
}

// Toast 工具类
window.Toast = {
    _container: null,
    _styleReady: false,

    _init() {
        if (!this._container) {
            this._container = document.createElement('div');
            this._container.id = 'toast-container';
            
            const localMount = document.getElementById('local-toast-mount');
            if (localMount) {
                localMount.appendChild(this._container);
                this._container.style.cssText = `
                    position: absolute;
                    bottom: 10px;
                    left: 0;
                    width: 100%;
                    align-items: center;
                    pointer-events: none;
                    z-index: 9999;
                    display: flex;
                    flex-direction: column;
                `;
            } else {
                document.body.appendChild(this._container);
                this._container.style.cssText = `
                    position: fixed;
                    top: 100px;
                    left: 50%;
                    transform: translateX(-50%);
                    z-index: 9999;
                    display: flex;
                    flex-direction: column;
                    align-items: center;
                    pointer-events: none;
                `;
            }
        }

        if (!this._styleReady) {
            const existingStyle = document.getElementById('toast-style');
            if (!existingStyle) {
                const style = document.createElement('style');
                style.id = 'toast-style';
                style.textContent = `
                    .toast-item {
                        display: flex;
                        align-items: center;
                        padding: 16px 32px;
                        font-size: 16px;
                        border-radius: 12px;
                        backdrop-filter: blur(4px);
                        margin-bottom: 12px;
                        color: white;
                        background-color: rgba(15, 23, 42, 0.85);
                        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.15);
                        animation: toast-in 0.3s ease forwards;
                        transition: opacity 0.3s ease, transform 0.3s ease;
                        min-width: 200px;
                        pointer-events: auto;
                    }
                    .toast-item svg {
                        width: 24px;
                        height: 24px;
                        margin-right: 12px;
                        flex-shrink: 0;
                    }
                    .toast-success {
                        background-color: rgba(34, 197, 94, 0.9);
                    }
                    .toast-error {
                        background-color: rgba(239, 68, 68, 0.9);
                    }
                    .toast-info {
                        background-color: rgba(59, 130, 246, 0.9);
                    }
                    @keyframes toast-in {
                        from { opacity: 0; transform: translateY(-20px); }
                        to { opacity: 1; transform: translateY(0); }
                    }
                    .toast-out {
                        opacity: 0;
                        transform: translateY(-20px);
                    }
                `;
                document.head.appendChild(style);
            }
            this._styleReady = true;
        }
    },

    success(msg) {
        this._show(msg, 'success');
    },

    error(msg) {
        this._show(msg, 'error');
    },

    info(msg) {
        this._show(msg, 'info');
    },

    _show(msg, type) {
        this._init();
        
        const toast = document.createElement('div');
        toast.className = `toast-item toast-${type}`;
        
        let icon = '';
        if (type === 'success') {
            icon = `<svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"></path></svg>`;
        } else if (type === 'info') {
            icon = `<svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path></svg>`;
        } else {
            icon = `<svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path></svg>`;
        }

        toast.innerHTML = `${icon}<span>${msg}</span>`;
        this._container.appendChild(toast);

        // 3秒后自动移除
        setTimeout(() => {
            toast.classList.add('toast-out');
            setTimeout(() => {
                toast.remove();
            }, 300);
        }, 3000);
    }
};

// Custom Confirm 对话框
window.CustomConfirm = {
    _modal: null,
    _resolve: null,

    _init() {
        if (this._modal) return;

        this._modal = document.createElement('div');
        this._modal.id = 'confirm-modal';
        this._modal.style.cssText = `
            position: fixed;
            inset: 0;
            z-index: 10000;
            display: none;
            align-items: center;
            justify-content: center;
            padding: 16px;
            background: rgba(15, 23, 42, 0.4);
            backdrop-filter: blur(4px);
            -webkit-backdrop-filter: blur(4px);
        `;
        this._modal.innerHTML = `
            <div class="bg-white rounded-2xl w-full max-w-sm overflow-hidden shadow-2xl transform transition-all scale-95 opacity-0 duration-300" id="confirm-card">
                <div class="p-8 text-center">
                    <div class="w-16 h-16 bg-red-50 text-red-500 rounded-full flex items-center justify-center mx-auto mb-4">
                        <svg class="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path></svg>
                    </div>
                    <h3 class="text-xl font-bold text-slate-800 mb-2" id="confirm-title">确认操作</h3>
                    <p class="text-slate-500" id="confirm-message">您确定要执行此操作吗？此操作可能无法撤销。</p>
                </div>
                <div class="flex border-t border-slate-100">
                    <button id="confirm-cancel" class="flex-1 py-4 text-sm font-bold text-slate-400 hover:bg-slate-50 transition-colors border-r border-slate-100">取消</button>
                    <button id="confirm-ok" class="flex-1 py-4 text-sm font-bold text-red-500 hover:bg-red-50 transition-colors">确定删除</button>
                </div>
            </div>
        `;
        document.body.appendChild(this._modal);

        this._modal.querySelector('#confirm-cancel').addEventListener('click', () => this._handle(false));
        this._modal.querySelector('#confirm-ok').addEventListener('click', () => this._handle(true));
        this._modal.addEventListener('click', (e) => {
            if (e.target === this._modal) this._handle(false);
        });
    },

    show(title, message, okText = '确定', type = 'danger') {
        this._init();
        
        // 如果之前有没处理完的 promise，强制设为 false 避免积压
        if (this._resolve) {
            this._resolve(false);
            this._resolve = null;
        }
        
        // 每次 show 时重置绑定的事件，避免 Turbo 下多次调用导致多重绑定
        const newCancelBtn = this._modal.querySelector('#confirm-cancel').cloneNode(true);
        const oldCancelBtn = this._modal.querySelector('#confirm-cancel');
        oldCancelBtn.parentNode.replaceChild(newCancelBtn, oldCancelBtn);
        
        const newOkBtn = this._modal.querySelector('#confirm-ok').cloneNode(true);
        const oldOkBtn = this._modal.querySelector('#confirm-ok');
        oldOkBtn.parentNode.replaceChild(newOkBtn, oldOkBtn);
        
        newCancelBtn.addEventListener('click', () => this._handle(false));
        newOkBtn.addEventListener('click', () => this._handle(true));
        
        const card = this._modal.querySelector('#confirm-card');
        const iconContainer = this._modal.querySelector('.w-16.h-16');
        const okBtn = newOkBtn;
        
        // 设置文本
        this._modal.querySelector('#confirm-title').innerText = title;
        this._modal.querySelector('#confirm-message').innerText = message;
        okBtn.innerText = okText;

        // 根据类型设置样式
        if (type === 'danger') {
            iconContainer.className = 'w-16 h-16 bg-red-50 text-red-500 rounded-full flex items-center justify-center mx-auto mb-4';
            okBtn.className = 'flex-1 py-4 text-sm font-bold text-red-500 hover:bg-red-50 transition-colors';
            iconContainer.innerHTML = `<svg class="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path></svg>`;
        } else {
            // 默认为 primary 风格
            iconContainer.className = 'w-16 h-16 bg-blue-50 text-blue-500 rounded-full flex items-center justify-center mx-auto mb-4';
            okBtn.className = 'flex-1 py-4 text-sm font-bold text-blue-500 hover:bg-blue-50 transition-colors';
            iconContainer.innerHTML = `<svg class="w-8 h-8" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"></path></svg>`;
        }

        this._modal.style.display = 'flex';
        setTimeout(() => {
            card.classList.remove('scale-95', 'opacity-0');
            card.classList.add('scale-100', 'opacity-100');
        }, 10);

        return new Promise((resolve) => {
            this._resolve = resolve;
        });
    },

    forceClose() {
        if (!this._modal) return;
        const card = this._modal.querySelector('#confirm-card');
        if (card) {
            card.classList.remove('scale-100', 'opacity-100');
            card.classList.add('scale-95', 'opacity-0');
        }
        this._modal.style.display = 'none';
        if (this._resolve) {
            this._resolve(false);
            this._resolve = null;
        }
    },

    _handle(result) {
        const card = this._modal.querySelector('#confirm-card');
        card.classList.remove('scale-100', 'opacity-100');
        card.classList.add('scale-95', 'opacity-0');
        
        setTimeout(() => {
            this._modal.style.display = 'none';
            if (this._resolve) {
                this._resolve(result);
                this._resolve = null;
            }
        }, 300);
    }
};

if (!window.__b2bEscListenerAdded) {
    window.__b2bEscListenerAdded = true;
    window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            const candidates = Array.from(document.querySelectorAll(
                '.modal, .modal-overlay, [role="dialog"], [id$="Modal"]'
            )).filter((el) => {
                const id = el.id || '';
                if (el.classList.contains('glass-modal')) return false;
                if (/ModalImage$/i.test(id)) return false;
                return true;
            });

            const isVisible = (el) =>
                !el.classList.contains('hidden') && getComputedStyle(el).display !== 'none';

            const modal = [...candidates].reverse().find(isVisible);
            if (!modal) return;

            modal.querySelectorAll('.glass-modal.hidden').forEach((el) => el.classList.remove('hidden'));

            let closeEl = modal.querySelector('#closeModalBtn, .close-btn, [data-close], [id^="close"][id*="Modal"]');
            if (!closeEl) {
                const bx = modal.querySelector('.bx-x');
                if (bx) closeEl = bx.closest('button, a') || bx;
            }

            if (closeEl) {
                closeEl.click();
                return;
            }

            modal.classList.add('hidden');
            modal.classList.remove('flex');
            modal.classList.remove('active');
        }
    });
}
})();
