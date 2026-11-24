        // 提交时沿用 API 字段名，避免浏览器按输入框的 name 或 id 识别为登录密码。
        document.querySelectorAll('input[data-submit-name]').forEach((input) => {
            input.form.addEventListener('formdata', ({ formData }) => {
                formData.set(input.dataset.submitName, input.value);
            });
        });

        // Handle initial load
        (async () => {
            // 异步加载学校列表
            let schoolData = [];
            try {
                const res = await fetch('/api/schools');
                const json = await res.json();
                if (json.success && json.data) {
                    schoolData = json.data.map(s => ({ id: s.schoolId, name: s.schoolName }));
                    
                    // 初始化“添加用户”和“编辑用户”的 ModernSelect
                    new ModernSelect('add_school_select_modern', {
                        data: schoolData,
                        originalSelect: document.getElementById('add_school_id'),
                        placeholder: '搜索并选择学校...',
                        enableIndex: true,
                        desktopModal: true
                    });
                    
                    new ModernSelect('edit_school_select_modern', {
                        data: schoolData,
                        originalSelect: document.getElementById('edit_school_id'),
                        placeholder: '搜索并选择学校...',
                        enableIndex: true,
                        desktopModal: true
                    });
                }
            } catch(e) { console.error("加载学校列表失败:", e); }

            // 初始化“推送组”类型选择 ModernSelect，支持切换时联动下方目标描述
            new ModernSelect('pg_notify_type_modern', {
                data: [
                    { id: 'group', name: 'QQ 机器人群聊' },
                    { id: 'private', name: 'QQ 机器人私聊' },
                    { id: 'tgbot', name: 'Telegram 机器人' }
                ],
                originalSelect: document.getElementById('pg_qq_notify_type'),
                placeholder: '请选择推送类型...',
                enableSearch: false,
                fullScreenMobile: false,
                onSelect: (id) => {
                    if (typeof updatePushTargetUI === 'function') {
                        updatePushTargetUI(id);
                    }
                }
            });

            const typeSelect = document.getElementById('pg_qq_notify_type');
            if (typeSelect) {
                typeSelect.addEventListener('change', (e) => {
                    if (typeof updatePushTargetUI === 'function') {
                        updatePushTargetUI(e.target.value);
                    }
                });
            }

            initSettingsForm();
            initMobileTabMenu();

            const params = new URLSearchParams(window.location.search);
            const urlTab = params.get('tab');
            const savedTab = urlTab || localStorage.getItem('activeTab') || 'accounts';
            switchTab(savedTab);
            
            // 无论当前在哪个标签，都需要拉取路线组字典（任务组管理依赖 availableGroups）
            if (savedTab !== 'routes' && savedTab !== 'schedules') {
                loadRouteGroups();
            }
        })();
