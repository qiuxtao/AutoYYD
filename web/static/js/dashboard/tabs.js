        // ================= Tab System =================
        function getTabLabel(tabId) {
            const tabButton = document.getElementById('tab-btn-' + tabId);
            return tabButton ? tabButton.textContent.trim() : '账户授权中心';
        }

        function closeMobileTabMenu() {
            const switcher = document.querySelector('.mobile-tab-switcher');
            const toggle = document.getElementById('mobileTabToggle');
            if (!switcher || !toggle) return;
            switcher.classList.remove('open');
            toggle.setAttribute('aria-expanded', 'false');
        }

        function setActiveTabUi(tabId) {
            const current = document.getElementById('mobileTabCurrent');
            if (current) current.textContent = getTabLabel(tabId);

            document.querySelectorAll('.mobile-tab-menu-item').forEach(item => {
                const isActive = item.dataset.tabId === tabId;
                item.classList.toggle('active', isActive);
                item.setAttribute('aria-current', isActive ? 'page' : 'false');
            });
        }

        function initMobileTabMenu() {
            const switcher = document.querySelector('.mobile-tab-switcher');
            const toggle = document.getElementById('mobileTabToggle');
            const menu = document.getElementById('mobileTabMenu');
            if (!switcher || !toggle || !menu) return;
            let pointerStartedInsideSwitcher = false;

            menu.innerHTML = '';
            document.querySelectorAll('.nav-tab').forEach(tab => {
                const tabId = tab.id.replace('tab-btn-', '');
                const item = document.createElement('button');
                item.type = 'button';
                item.className = 'mobile-tab-menu-item';
                item.dataset.tabId = tabId;
                item.setAttribute('role', 'menuitem');
                item.textContent = tab.textContent.trim();
                item.addEventListener('click', () => {
                    switchTab(tabId);
                    closeMobileTabMenu();
                });
                menu.appendChild(item);
            });

            toggle.addEventListener('click', () => {
                const willOpen = !switcher.classList.contains('open');
                switcher.classList.toggle('open', willOpen);
                toggle.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
            });

            document.addEventListener('pointerdown', event => {
                pointerStartedInsideSwitcher = switcher.contains(event.target);
            }, true);

            document.addEventListener('click', event => {
                if (!switcher.classList.contains('open')) {
                    pointerStartedInsideSwitcher = false;
                    return;
                }

                const clickedInsideSwitcher = switcher.contains(event.target);
                if (!clickedInsideSwitcher && !pointerStartedInsideSwitcher) {
                    closeMobileTabMenu();
                }
                pointerStartedInsideSwitcher = false;
            });

            document.addEventListener('keydown', event => {
                if (event.key === 'Escape') {
                    closeMobileTabMenu();
                }
            });
        }

        function switchTab(tabId) {
            const pane = document.getElementById('tab-pane-' + tabId);
            const tabButton = document.getElementById('tab-btn-' + tabId);
            if (!pane || !tabButton) {
                tabId = 'accounts';
            }
            document.querySelectorAll('.tab-pane').forEach(el => el.classList.remove('active'));
            document.querySelectorAll('.nav-tab').forEach(el => {
                el.classList.remove('active');
                el.setAttribute('aria-selected', 'false');
            });
            document.getElementById('tab-pane-' + tabId).classList.add('active');
            document.getElementById('tab-btn-' + tabId).classList.add('active');
            document.getElementById('tab-btn-' + tabId).setAttribute('aria-selected', 'true');
            setActiveTabUi(tabId);

            localStorage.setItem('activeTab', tabId);

            // 切换到日志页时回到顶部（日志面板有独立的内部滚动容器，不需要隐藏外部滚动条）
            if (tabId === 'logs') {
                window.scrollTo(0, 0);
            }

            if (tabId === 'logs') {
                fetchLogs(true);
                if (window.logInterval) clearInterval(window.logInterval);
                const isAuto = document.getElementById('autoRefreshLogToggle')?.checked ?? true;
                if (isAuto) {
                    window.logInterval = setInterval(() => fetchLogs(false), 2000);
                }
            } else if (tabId === 'schedules') {
                if (window.logInterval) clearInterval(window.logInterval);
                loadRouteGroups();
            } else if (tabId === 'routes') {
                if (window.logInterval) clearInterval(window.logInterval);
                loadRouteGroups();
            } else {
                if (window.logInterval) clearInterval(window.logInterval);
            }
        }
