        async function toggleTaskActive(scheduleId, checkbox) {
            const originalState = !checkbox.checked;
            try {
                const res = await fetch(`/api/schedules/${scheduleId}/toggle_active`, { method: 'POST' });
                const data = await res.json();
                if (!data.success) {
                    showAlert("状态更新失败: " + data.message);
                    checkbox.checked = originalState;
                }
            } catch (e) {
                showAlert("网络错误");
                checkbox.checked = originalState;
            }
        }
        
        window.allScheduleGroups = {};
        window.currentSelectedScheduleGroupId = null;
        const defaultSchedulePeriod = { name: '全天', start: '00:00', end: '23:59', target: 0 };
        let currentExecModalStepIds = new Set();
        let currentExecModalStepFingerprints = new Set();

        function resetExecTerminalLogs() {
            const logsEl = document.getElementById("execTerminalLogs");
            if (logsEl) logsEl.innerHTML = "";
            currentExecModalStepIds.clear();
            currentExecModalStepFingerprints.clear();
        }

        function formatRunDays(runDaysStr) {
            if (!runDaysStr || runDaysStr === '1,2,3,4,5,6,7') return '每日执行';
            const daysMap = { '1': '周一', '2': '周二', '3': '周三', '4': '周四', '5': '周五', '6': '周六', '7': '周日' };
            const parts = String(runDaysStr).split(',').map(d => d.trim()).filter(Boolean);
            if (parts.length === 5 && ['1','2','3','4','5'].every(d => parts.includes(d))) return '周一至周五';
            if (parts.length === 2 && ['6','7'].every(d => parts.includes(d))) return '仅周末';
            return parts.map(d => daysMap[d] || d).join('、');
        }
        
        function openScheduleForm() {
            const rows = document.getElementById('add_sched_custom_rows');
            if (!rows.childElementCount) {
                addCustomSchedulePeriod('add', defaultSchedulePeriod);
            }
            openModal('scheduleModal');
        }

        function addCustomSchedulePeriod(mode, period = null) {
            const container = document.getElementById(`${mode}_sched_custom_rows`);
            const template = document.getElementById('customSchedulePeriodRow');
            const row = template.content.firstElementChild.cloneNode(true);
            row.querySelectorAll('[data-period-field]').forEach(input => {
                const field = input.dataset.periodField;
                input.value = period?.[field] ?? (field === 'target' ? '0' : '');
            });
            row.querySelector('[data-remove-period]').addEventListener('click', () => {
                row.remove();
                updateSchedulePeriodControls(mode);
            });
            container.append(row);
            updateSchedulePeriodControls(mode);
            if (!period) row.querySelector('input').focus();
        }

        function showScheduleFormError(mode, message) {
            const error = document.getElementById(`${mode}_sched_custom_error`);
            error.textContent = message;
            error.hidden = !message;
        }

        function updateSchedulePeriodControls(mode) {
            const rows = document.getElementById(`${mode}_sched_custom_rows`);
            for (const button of rows.querySelectorAll('[data-remove-period]')) {
                button.style.display = rows.childElementCount > 1 ? '' : 'none';
            }
            showScheduleFormError(mode, '');
        }

        function readCustomSchedulePeriods(mode) {
            const container = document.getElementById(`${mode}_sched_custom_rows`);
            return Array.from(container.querySelectorAll('[data-custom-period]'), row => {
                const fields = Object.fromEntries(Array.from(row.querySelectorAll('[data-period-field]'), input => [
                    input.dataset.periodField, input.value.trim()
                ]));
                return { ...fields, target: fields.target === '' ? NaN : Number(fields.target) };
            });
        }

        function validateCustomSchedulePeriods(periods) {
            if (!periods.length) return '请填写至少一个运行时段。';
            const clock = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
            for (const [index, period] of periods.entries()) {
                const { name, start, end, trigger_time, target } = period;
                const label = `第 ${index + 1} 个时段`;
                if (!name) return `${label}需要填写名称。`;
                if (![start, end, trigger_time].every(time => clock.test(time))) {
                    return `${label}需要有效的开始、结束和触发时间。`;
                }
                const inWindow = start <= end
                    ? start <= trigger_time && trigger_time <= end
                    : trigger_time >= start || trigger_time <= end;
                if (!inWindow) return `${label}的触发时间须在起止时间内。`;
                if (!Number.isSafeInteger(target) || target < 0) return `${label}的目标次数须为非负整数。`;
            }
            return '';
        }

        async function submitScheduleForm(event, mode) {
            event.preventDefault();
            const form = event.currentTarget;
            const periods = readCustomSchedulePeriods(mode);
            const error = validateCustomSchedulePeriods(periods);
            showScheduleFormError(mode, error);
            if (error) return;

            const data = new FormData(form);
            data.set('custom_periods', JSON.stringify(periods));

            const submit = form.querySelector('button[type="submit"]');
            submit.disabled = true;
            try {
                const response = await fetch(form.action, { method: 'POST', body: data });
                if (response.ok && response.redirected) {
                    window.location.assign(response.url);
                    return;
                }
                const result = await response.json().catch(() => null);
                if (!response.ok || !result?.success) {
                    throw new Error(typeof result?.detail === 'string' ? result.detail : `保存任务组失败（${response.status}）`);
                }
                closeModal(mode === 'edit' ? 'editScheduleModal' : 'scheduleModal');
                await loadSchedules();
            } catch (err) {
                showScheduleFormError(mode, err.message || '保存任务组时发生网络错误。');
            } finally {
                submit.disabled = false;
            }
        }

        function editGroup(groupKey) {
            const group = window.allScheduleGroups[groupKey];
            if (!group) return;
            document.getElementById('edit_group_id').value = group.group_id;
            document.getElementById('edit_group_name').value = group.group_name || '';
            const customPeriods = group.custom_periods?.length ? group.custom_periods : (group.editable_periods || [{
                ...defaultSchedulePeriod, trigger_time: group.target_time, target: group.target_run_count || 0,
            }]);
            document.getElementById('edit_sched_custom_rows').replaceChildren();
            customPeriods.forEach(period => addCustomSchedulePeriod('edit', period));
            
            // 更新 ModernSelect 的值
            const ms = ModernSelect.instances.get('edit_sched_route_modern');
            if (ms) {
                ms.setValue(group.route_type);
            } else {
                document.getElementById('edit_sched_route').value = group.route_type;
            }
            
            document.getElementById('edit_sched_delay').value = group.random_delay_minutes;
            
            const userIds = group.tasks.map(task => task.user_id);
            document.querySelectorAll('.edit-group-user-cb').forEach(cb => {
                cb.checked = userIds.includes(parseInt(cb.value));
            });

            const runDays = (group.run_days || '1,2,3,4,5,6,7').split(',');
            document.querySelectorAll('.edit-group-rundays-cb').forEach(cb => {
                cb.checked = runDays.includes(cb.value);
            });

            openModal('editScheduleModal');
        }

        /**
         * ModernSelect - 现代感的高性能可搜索选择器
         */

        function updateScheduleGroupSelect(groupKeys, groups, selectedKey) {
            const container = document.getElementById('schedule_group_select_modern');
            if (!container) return;

            if (!groupKeys || groupKeys.length === 0) {
                container.innerHTML = '<div class="select-search-trigger" style="opacity:0.6;"><span class="select-search-value">暂无任务组</span></div>';
                return;
            }

            const data = groupKeys.map(key => {
                const g = groups[key];
                const activeCount = g.tasks.filter(t => t.is_active).length;
                const totalCount = g.tasks.length;
                const gName = g.group_name || '未命名任务组';
                return {
                    id: key,
                    name: `${gName} (${activeCount}/${totalCount}人)`
                };
            });

            let ms = typeof ModernSelect !== 'undefined' && ModernSelect.instances ? ModernSelect.instances.get('schedule_group_select_modern') : null;
            if (!ms) {
                new ModernSelect('schedule_group_select_modern', {
                    data: data,
                    value: selectedKey,
                    placeholder: '请选择任务组...',
                    enableSearch: false,
                    fullScreenMobile: false,
                    enableSort: false,
                    onSelect: (id) => {
                        onScheduleGroupChange(id);
                    }
                });
            } else {
                ms.data = data;
                ms.selectedValue = selectedKey;
                ms.enableSort = false;
                ms.onSelect = (id) => onScheduleGroupChange(id);
                ms.init();
            }
        }

        function onScheduleGroupChange(groupId) {
            window.currentSelectedScheduleGroupId = groupId;
            renderSelectedScheduleGroup(groupId);
        }

        function renderSelectedScheduleGroup(groupId) {
            const tbody = document.getElementById('schedulesTableBody');
            const metaCard = document.getElementById('scheduleGroupMetaCard');
            if (!tbody) return;

            const group = window.allScheduleGroups ? window.allScheduleGroups[groupId] : null;
            if (!group) {
                if (metaCard) metaCard.style.display = 'none';
                tbody.innerHTML = '<tr><td colspan="5"><div class="empty-state">未选择或不存在此任务组</div></td></tr>';
                return;
            }

            // 渲染组配置摘要卡片
            if (metaCard) {
                const safeGroupId = safeJS(group.group_id);
                const safeGroupName = safeJS(group.group_name);

                const isMissing = window.availableGroups && !window.availableGroups.includes(group.route_type);
                const routeDisplay = isMissing ? `<span style="text-decoration:line-through; color:#ef4444;">${escapeHtml(group.route_type)}</span> <span style="color:#ef4444; font-size:11px;">(路线已丢失)</span>` : `${escapeHtml(group.route_type)}`;
                const customPeriods = group.custom_periods || group.editable_periods || [];
                const timeBadges = customPeriods.length ? customPeriods.map(period => `
                    <span class="badge badge-info">
                        ${escapeHtml(period.name)} ${escapeHtml(period.start)}–${escapeHtml(period.end)} · ${escapeHtml(period.trigger_time)} 触发
                    </span>`).join('') : `
                    <span style="color:var(--primary); font-weight:700; background:rgba(59,130,246,0.1); border:1px solid rgba(59,130,246,0.25); padding:2px 8px; border-radius:6px; display:flex; align-items:center; gap:4px;">
                        <i class="far fa-clock"></i> ${escapeHtml(group.target_time)}
                    </span>
                `;
                const targetRunsBadge = group.target_run_count > 0
                    ? `<span style="color:#f59e0b; background:rgba(245,158,11,0.1); border:1px solid rgba(245,158,11,0.25); padding:2px 8px; border-radius:6px; font-size:12px;"><i class="fas fa-flag" style="margin-right:4px;"></i>目标 ${group.target_run_count} 次</span>` 
                    : '';

                metaCard.style.display = 'block';
                metaCard.innerHTML = `
                    <div style="display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:12px;">
                        <div style="display:flex; align-items:center; flex-wrap:wrap; gap:10px; font-size:13px;">
                            ${timeBadges}
                            <span style="color:var(--text-main); background:rgba(255,255,255,0.06); padding:2px 8px; border-radius:6px;">
                                ${formatRunDays(group.run_days)}
                            </span>
                            <span style="color:var(--text-muted); background:rgba(255,255,255,0.04); padding:2px 8px; border-radius:6px;">
                                随机延时: ${group.random_delay_minutes} 分钟
                            </span>
                            <span style="color:var(--text-main); background:rgba(255,255,255,0.06); padding:2px 8px; border-radius:6px; display:flex; align-items:center; gap:4px;">
                                <i class="fas fa-route" style="opacity:0.8;"></i> ${routeDisplay}
                            </span>
                            ${customPeriods.length ? '' : targetRunsBadge}
                        </div>
                        <div style="display:flex; align-items:center; gap:8px; margin-left:auto;">
                            <button type="button" class="btn btn-warning btn-sm" style="white-space:nowrap;" data-edit-schedule-group>
                                编辑组配置
                            </button>
                            <form id="delete-group-${safeGroupId}" action="/schedules/delete_group" method="POST" style="margin:0;">
                                <input type="hidden" name="group_id" value="${group.group_id}">
                                <button type="button" class="btn btn-danger btn-sm" style="white-space:nowrap;" onclick="showConfirmModal('确认删除', '确定要彻底删除【${safeGroupName || '该任务组'}】吗？此操作不可恢复。', () => document.getElementById('delete-group-${safeGroupId}').submit())">
                                    全组删除
                                </button>
                            </form>
                        </div>
                    </div>
                `;
                metaCard.querySelector('[data-edit-schedule-group]').addEventListener('click', () => editGroup(groupId));
            }

            // 渲染平铺表格
            if (!group.tasks || group.tasks.length === 0) {
                tbody.innerHTML = '<tr><td colspan="5"><div class="empty-state">该任务组尚未关联任何账户</div></td></tr>';
                return;
            }

            const autoStatuses = {
                waiting: { label: '等待自动执行', style: 'badge-neutral' },
                running: { label: '自动执行中', style: 'badge-info' },
                pending: { label: '今日待确认', style: 'badge-warning' },
                qualified: { label: '今日已达上限', style: 'badge-success' }
            };
            let html = '';
            group.tasks.forEach(s => {
                const status = (s.last_run_status || '未运行').trim();
                let statusBadge = `<span class="badge badge-neutral badge-status">${escapeHtml(status)}</span>`;
                if (status === 'Success' || status === 'Completed' || status === '已完成') {
                    statusBadge = '<span class="badge badge-success badge-status">已完成</span>';
                } else if (status === 'Failed' || status === '失败') {
                    statusBadge = '<span class="badge badge-error badge-status">失败</span>';
                } else if (status === 'Finished (Target Reached)' || status.includes('Target Reached') || status === '已达标') {
                    statusBadge = '<span class="badge badge-warning badge-status" title="已达到设定目标次数，任务已自动停用">已达标</span>';
                } else if (status === 'Running' || status === '运行中') {
                    statusBadge = '<span class="badge badge-info badge-status">运行中</span>';
                } else if (status === 'Pending' || status === '未运行') {
                    statusBadge = '<span class="badge badge-neutral badge-status">未运行</span>';
                }
                
                const autoStatus = autoStatuses[s.auto_status];
                const autoStatusBadge = autoStatus
                    ? `<div style="margin-top:4px;"><span class="badge ${autoStatus.style} badge-status" title="今日自动调度状态">${autoStatus.label}</span></div>`
                    : '';
                const dailyCount = s.daily_run_limit > 0
                    ? `<div style="margin-top:4px; color:var(--text-muted); font-size:11px;">今日确认合格 ${s.daily_qualified_count}/${s.daily_run_limit}</div>`
                    : '';

                const qualified = s.current_qualified_runs || 0;
                const morningRuns = s.current_morning_runs || 0;
                const nightRuns = s.current_night_runs || 0;
                const effectivePeriod = (s.run_period || group.run_period || 'any').toLowerCase();
                const target = s.target_run_count || 0;
                const syncStatus = s.term_sync_status || 'success';
                const syncError = s.term_sync_error || '';
                const progStyle = "margin-left: 8px; font-size: 11px; padding: 0 7px; height: 20px; min-width: auto; line-height: 18px; border-radius: 10px;";
                let termProgressHtml = '';

                const periodQualified = effectivePeriod === 'morning'
                    ? morningRuns
                    : (effectivePeriod === 'night' ? nightRuns : qualified);
                const periodIcon = effectivePeriod === 'morning'
                    ? '☀️ 晨跑'
                    : (effectivePeriod === 'night' ? '🌙 夜跑' : '🏃 累计');

                const syncFailureBadge = syncStatus === 'failed'
                    ? `<span class="badge badge-error" style="${progStyle}; cursor:pointer;" title="学期进度同步失败: ${escapeHtml(syncError)}">⚠️ 同步失败</span>`
                    : '';
                if (s.custom_periods?.length) {
                    termProgressHtml = s.custom_periods.map((period, index) => {
                        const count = s.custom_period_progress?.[index];
                        const synced = Number.isInteger(count);
                        const targetText = period.target > 0 ? `/${period.target}` : ' 次';
                        const progress = synced ? `${count}${targetText}` : (period.target > 0 ? `待同步 · 目标 ${period.target}` : '待同步');
                        const badge = !synced ? 'badge-neutral' : (period.target > 0 && count >= period.target ? 'badge-warning' : 'badge-info');
                        return `<span class="badge ${badge}" style="${progStyle} margin-bottom:4px;">${escapeHtml(period.name)} ${progress}</span>`;
                    }).join('') + syncFailureBadge;
                } else if (syncFailureBadge) {
                    termProgressHtml = syncFailureBadge;
                } else if (target > 0) {
                    if (periodQualified >= target) {
                        termProgressHtml = `<span class="badge badge-warning" style="${progStyle}" title="该时段合格: ${periodQualified} 次 / 目标: ${target} 次 (已达标)">🎯 ${periodIcon} ${periodQualified}/${target}</span>`;
                    } else {
                        termProgressHtml = `<span class="badge badge-info" style="${progStyle}" title="该时段合格: ${periodQualified} 次 / 目标: ${target} 次">${periodIcon} ${periodQualified}/${target}</span>`;
                    }
                } else {
                    termProgressHtml = '<span style="color:var(--text-muted);">—</span>';
                }
                
                html += `
                <tr>
                    <td data-label="账户" style="vertical-align: middle;">
                        <div style="display:flex; align-items:center;">
                            <label class="switch" style="margin-bottom:0;">
                                <input type="checkbox" ${s.is_active ? 'checked' : ''} onchange="toggleTaskActive(${s.id}, this)">
                                <span class="slider"></span>
                            </label>
                            <span style="margin-left: 10px; font-weight: 500;">${escapeHtml(s.username)}</span>
                        </div>
                    </td>
                    <td data-label="学期进度" style="vertical-align: middle;">
                        ${termProgressHtml}
                    </td>
                    <td data-label="上次状态" style="vertical-align: middle;">${statusBadge}${autoStatusBadge}${dailyCount}</td>
                    <td data-label="结束时间" class="log-time" style="vertical-align: middle;">${escapeHtml(s.last_run_time || '-')}</td>
                    <td data-label="操作" style="vertical-align: middle; white-space: nowrap; min-width: 175px;">
                        <div class="action-cell" style="display:flex; gap:8px; align-items: center; flex-wrap: nowrap;" onclick="event.stopPropagation();">
                            ${s.is_running ? `
                                <button type="button" class="btn btn-danger btn-xs" style="white-space:nowrap; flex-shrink:0;" title="立即终止此正在运行的打卡任务" onclick="stopScheduleFromList(${s.id}, '${safeJS(s.username)}')">停止运行</button>
                            ` : `
                                <button type="button" class="btn btn-info btn-xs" style="white-space:nowrap; flex-shrink:0;" title="立即执行并查看实时打卡终端" onclick="runScheduleNow(${s.id}, '${safeJS(s.username)}')">立即执行</button>
                            `}
                            <button type="button" class="btn btn-secondary btn-xs" style="white-space:nowrap; flex-shrink:0;" title="查看运行日志（运行中将展示实时打卡内容）" onclick="viewScheduleLogs(${s.id}, '${safeJS(s.username)}')">查看日志</button>
                        </div>
                    </td>
                </tr>`;
            });
            tbody.innerHTML = html;
        }

        async function loadSchedules() {
            const tbody = document.getElementById('schedulesTableBody');
            const metaCard = document.getElementById('scheduleGroupMetaCard');
            if (!tbody) return;

            try {
                const res = await fetch('/api/schedules');
                const result = await res.json();
                if (result.success) {
                    if (!result.data || result.data.length === 0) {
                        window.allScheduleGroups = {};
                        updateScheduleGroupSelect([], {}, null);
                        if (metaCard) metaCard.style.display = 'none';
                        tbody.innerHTML = '<tr><td colspan="5"><div class="empty-state">尚未创建任何调度任务组，请点击右上角【添加任务组】</div></td></tr>';
                        return;
                    }

                    const groups = {};
                    result.data.forEach(s => {
                        const key = String(s.group_id || `${s.target_time}-${s.route_type}-${s.random_delay_minutes}`);
                        if (!groups[key]) {
                            groups[key] = {
                                group_id: s.group_id,
                                group_name: s.group_name,
                                target_time: s.target_time,
                                route_type: s.route_type,
                                random_delay_minutes: s.random_delay_minutes,
                                run_days: s.run_days || '1,2,3,4,5,6,7',
                                target_run_count: s.target_run_count || 0,
                                run_period: s.run_period || 'any',
                                raw_run_period: s.raw_run_period || 'auto',
                                custom_periods: s.custom_periods,
                                editable_periods: s.editable_periods,
                                tasks: []
                            };
                        }
                        groups[key].tasks.push(s);
                    });

                    window.allScheduleGroups = groups;
                    const groupKeys = Object.keys(groups);

                    // 保持选中态：若之前选中的还在，则保持，否则默认选第1个
                    if (!window.currentSelectedScheduleGroupId || !groups[window.currentSelectedScheduleGroupId]) {
                        window.currentSelectedScheduleGroupId = groupKeys[0];
                    }

                    updateScheduleGroupSelect(groupKeys, groups, window.currentSelectedScheduleGroupId);
                    renderSelectedScheduleGroup(window.currentSelectedScheduleGroupId);
                } else {
                    tbody.innerHTML = `<tr><td colspan="5"><div class="empty-state" style="color:var(--danger)">加载失败: ${result.message}</div></td></tr>`;
                }
            } catch (e) {
                console.error("加载任务列表失败:", e);
                tbody.innerHTML = `<tr><td colspan="5"><div class="empty-state" style="color:var(--danger)">网络异常: ${e}</div></td></tr>`;
            }
        }

        function updateModalStatus(type, text) {
            const statusBadge = document.getElementById("execModalStatusBadge");
            const statusText = document.getElementById("execModalStatusText");
            const stopBtn = document.getElementById("execModalStopBtn");

            if (type === 'running') {
                if (statusBadge) statusBadge.style.display = "none";
                if (stopBtn) {
                    stopBtn.style.display = "inline-flex";
                    stopBtn.disabled = false;
                    stopBtn.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="4" width="16" height="16" rx="2"></rect></svg><span>停止运行</span>`;
                }
            } else {
                if (stopBtn) stopBtn.style.display = "none";
                if (statusBadge) {
                    statusBadge.style.display = "inline-flex";
                    if (statusText) statusText.innerText = text || "";
                    if (type === 'success') {
                        statusBadge.style.background = "rgba(74, 222, 128, 0.15)";
                        statusBadge.style.color = "#4ade80";
                        statusBadge.style.borderColor = "rgba(74, 222, 128, 0.3)";
                    } else if (type === 'failed' || type === 'error') {
                        statusBadge.style.background = "rgba(239, 68, 68, 0.15)";
                        statusBadge.style.color = "#f87171";
                        statusBadge.style.borderColor = "rgba(239, 68, 68, 0.3)";
                    } else {
                        statusBadge.style.background = "rgba(148, 163, 184, 0.15)";
                        statusBadge.style.color = "#94a3b8";
                        statusBadge.style.borderColor = "rgba(148, 163, 184, 0.3)";
                    }
                }
            }
        }

        async function stopCurrentRunningTask() {
            const inputEl = document.getElementById("current_exec_schedule_id");
            const scheduleId = (window.currentExecModalState && window.currentExecModalState.scheduleId) 
                || window.currentExecScheduleId 
                || (inputEl ? inputEl.value : null);

            const username = (window.currentExecModalState && window.currentExecModalState.username) 
                || window.currentExecUsername 
                || "该账户";

            if (!scheduleId) {
                showToast("未检测到当前选中的打卡任务", "warning");
                return;
            }

            showConfirmModal('停止打卡任务', `确定要立即终止【${username}】正在进行的打卡任务吗？`, async () => {
                const stopBtn = document.getElementById("execModalStopBtn");
                if (stopBtn) {
                    stopBtn.disabled = true;
                    stopBtn.innerText = "正在停止...";
                }

                // 立即关闭前端 SSE 连接，杜绝浏览器在停止过程中自动重连
                if (window.currentExecModalEventSource) {
                    window.currentExecModalEventSource.close();
                    window.currentExecModalEventSource = null;
                }

                try {
                    const formData = new FormData();
                    formData.append("schedule_id", scheduleId);
                    const resp = await fetch("/api/runs/stop", {
                        method: "POST",
                        body: formData
                    });
                    const res = await resp.json();
                    if (res.success) {
                        showToast(res.message, "warning");
                        appendExecModalLog(new Date().toLocaleTimeString(), "WARN", "打卡任务已终止。");
                        updateModalStatus('failed', '已停止运行');
                        if (window.currentExecModalState) {
                            window.currentExecModalState.isRunning = false;
                        }
                        setTimeout(loadSchedules, 500);
                    } else {
                        showToast(res.message || "停止请求失败", "error");
                        if (stopBtn) {
                            stopBtn.disabled = false;
                            stopBtn.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="4" width="16" height="16" rx="2"></rect></svg><span>停止运行</span>`;
                        }
                    }
                } catch (err) {
                    showToast("网络请求异常: " + err, "error");
                    if (stopBtn) {
                        stopBtn.disabled = false;
                        stopBtn.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="4" width="16" height="16" rx="2"></rect></svg><span>停止运行</span>`;
                    }
                }
            });
        }

        function stopScheduleFromList(scheduleId, username) {
            showConfirmModal('停止打卡任务', `确定要立即终止账户【${username}】正在进行的打卡任务吗？`, async () => {
                // 若当前控制台正连着此任务，立即切断 SSE
                if (window.currentExecModalEventSource && window.currentExecModalState && String(window.currentExecModalState.scheduleId) === String(scheduleId)) {
                    window.currentExecModalEventSource.close();
                    window.currentExecModalEventSource = null;
                    updateModalStatus('failed', '已停止运行');
                }

                try {
                    const formData = new FormData();
                    formData.append("schedule_id", scheduleId);
                    const resp = await fetch("/api/runs/stop", {
                        method: "POST",
                        body: formData
                    });
                    const res = await resp.json();
                    if (res.success) {
                        showToast(res.message, "warning");
                        setTimeout(loadSchedules, 500);
                    } else {
                        showToast(res.message || "停止失败", "error");
                    }
                } catch (err) {
                    showToast("网络异常: " + err, "error");
                }
            });
        }

        function populateExecModalHistoryOptions(data, selectedValue) {
            const container = document.getElementById("exec_modal_history_select_modern");
            if (!container) return;

            const selectData = [];
            if (data.is_running) {
                selectData.push({
                    id: "current",
                    name: "● 正在运行 (实时日志)"
                });
            }

            if (data.history && data.history.length > 0) {
                data.history.forEach(item => {
                    const statusLabel = item.status === 'Success' ? '成功' : '失败';
                    const miStr = item.mileage ? ` (${item.mileage}km)` : '';
                    selectData.push({
                        id: String(item.id),
                        name: `${item.run_time} - ${statusLabel}${miStr}`
                    });
                });
            }

            if (!data.is_running && (!data.history || data.history.length === 0)) {
                selectData.push({
                    id: "none",
                    name: "暂无历史运行记录"
                });
            }

            const currentVal = selectedValue ? String(selectedValue) : (selectData.length > 0 ? selectData[0].id : "");

            let ms = typeof ModernSelect !== 'undefined' && ModernSelect.instances ? ModernSelect.instances.get('exec_modal_history_select_modern') : null;
            if (!ms) {
                new ModernSelect('exec_modal_history_select_modern', {
                    data: selectData,
                    value: currentVal,
                    placeholder: '选择日志记录...',
                    enableSearch: false,
                    fullScreenMobile: false,
                    enableSort: false,
                    onSelect: (id) => {
                        switchExecModalRecord(id);
                    }
                });
            } else {
                ms.data = selectData;
                ms.selectedValue = currentVal;
                ms.enableSort = false;
                ms.onSelect = (id) => switchExecModalRecord(id);
                ms.init();
            }
        }

        function renderHistoryStepLogs(record) {
            resetExecTerminalLogs();
            const container = document.getElementById("execTerminalContainer");

            if (!record) {
                appendExecModalLog(new Date().toLocaleTimeString(), "INFO", "未找到对应的历史记录详情。");
                updateModalStatus('neutral', '无记录');
                return;
            }

            const isSuccess = record.status === 'Success';
            updateModalStatus(isSuccess ? 'success' : 'failed', isSuccess ? '打卡成功' : '打卡失败');

            const steps = (record.steps && Array.isArray(record.steps) && record.steps.length > 0)
                ? record.steps
                : (record.step_logs && Array.isArray(record.step_logs) && record.step_logs.length > 0 ? record.step_logs : null);

            if (steps && steps.length > 0) {
                steps.forEach(step => {
                    appendExecModalLog(step.time, step.level, step.msg, step.id);
                });
                // 若历史步骤中末尾未记录“执行流程已结束”，自动补充，以保持与正在运行结束时完全一致的控制台呈现
                const lastStep = steps[steps.length - 1];
                if (lastStep && lastStep.msg !== "执行流程已结束") {
                    appendExecModalLog(lastStep.time, "INFO", "执行流程已结束");
                }
            } else if (record.message) {
                const t = record.run_time ? (record.run_time.includes(" ") ? record.run_time.split(" ")[1] : record.run_time) : new Date().toLocaleTimeString();
                const lines = record.message.split('\n').map(l => l.trim()).filter(Boolean);
                if (lines.length > 0) {
                    lines.forEach(line => {
                        appendExecModalLog(t, isSuccess ? "SUCCESS" : "ERROR", line);
                    });
                } else {
                    appendExecModalLog(t, isSuccess ? "SUCCESS" : "ERROR", record.message);
                }
                appendExecModalLog(t, "INFO", "执行流程已结束");
            } else {
                appendExecModalLog(record.run_time || new Date().toLocaleTimeString(), "INFO", "此历史记录无详细步骤数据。");
            }

            if (container) {
                container.scrollTop = container.scrollHeight;
            }
        }

        function switchExecModalRecord(value) {
            if (!window.currentExecModalState) return;

            if (value === "current") {
                resetExecTerminalLogs();
                updateModalStatus('running', '正在执行中...');
                if (!window.currentExecModalEventSource) {
                    appendExecModalLog(new Date().toLocaleTimeString(), "INFO", "正在接入实时打卡控制台，同步任务进度...");
                    connectScheduleStream(window.currentExecModalState.scheduleId, false);
                } else if (window.currentExecModalState.currentRun && window.currentExecModalState.currentRun.steps) {
                    window.currentExecModalState.currentRun.steps.forEach(s => appendExecModalLog(s.time, s.level, s.msg, s.id));
                }
                return;
            }

            if (value === "none") {
                return;
            }

            // 查看历史某条记录
            if (window.currentExecModalEventSource) {
                window.currentExecModalEventSource.close();
                window.currentExecModalEventSource = null;
            }

            const historyList = window.currentExecModalState.history || [];
            const record = historyList.find(h => String(h.id) === String(value));
            if (record) {
                renderHistoryStepLogs(record);
            }
        }

        function connectScheduleStream(scheduleId, autoStart = false) {
            if (window.currentExecModalEventSource) {
                window.currentExecModalEventSource.close();
                window.currentExecModalEventSource = null;
            }

            const url = autoStart 
                ? `/api/runs/execute_stream?schedule_id=${scheduleId}&auto_start=true` 
                : `/api/runs/execute_stream?schedule_id=${scheduleId}`;
            const evtSource = new EventSource(url);
            window.currentExecModalEventSource = evtSource;

            evtSource.onmessage = function(event) {
                if (!event.data) return;
                try {
                    const data = JSON.parse(event.data);
                    if (data.msg) {
                        appendExecModalLog(data.time, data.level, data.msg, data.id);
                    }
                    if (data.done) {
                        evtSource.close();
                        window.currentExecModalEventSource = null;
                        if (data.level === "ERROR" || (data.msg && data.msg.includes("失败"))) {
                            updateModalStatus('failed', '执行失败');
                        } else {
                            updateModalStatus('success', '已完成');
                        }
                        loadSchedules();
                    }
                } catch (e) {
                    console.error("解析SSE日志异常:", e);
                }
            };

            evtSource.onerror = function(err) {
                console.warn("SSE连接断开:", err);
                if (window.currentExecModalEventSource) {
                    evtSource.close();
                    window.currentExecModalEventSource = null;
                }
                const statusText = document.getElementById("execModalStatusText");
                if (statusText && (statusText.innerText === "正在执行中..." || statusText.innerText.includes("连接"))) {
                    updateModalStatus('neutral', '连接已结束 (后台运行中)');
                    appendExecModalLog(new Date().toLocaleTimeString(), "WARN", "实时日志连接已断开，打卡任务仍在后台安全执行中。");
                }
                loadSchedules();
            };
        }

        function openExecutionModalHelper(username, scheduleId) {
            window.currentExecScheduleId = scheduleId;
            window.currentExecUsername = username;
            window.currentExecModalState = {
                scheduleId: scheduleId,
                username: username,
                isRunning: false,
                history: [],
                currentRun: null
            };

            const inputEl = document.getElementById("current_exec_schedule_id");
            if (inputEl) inputEl.value = scheduleId;

            const userBadge = document.getElementById("execModalUserBadge");
            if (userBadge) userBadge.innerText = username || `计划 #${scheduleId}`;
            if (typeof openModal === "function") {
                openModal('executionModal');
            } else {
                const modal = document.getElementById("executionModal");
                if (modal) modal.classList.add('active');
            }
        }

        function runScheduleNow(scheduleId, username) {
            openExecutionModalHelper(username, scheduleId);
            resetExecTerminalLogs();
            updateModalStatus('running', '正在执行中...');

            populateExecModalHistoryOptions({ is_running: true, history: [] }, 'current');

            appendExecModalLog(new Date().toLocaleTimeString(), "INFO", `初始化实时连接，开始调度任务 #${scheduleId}...`);

            // 异步获取历史记录用于填充选择器
            fetch(`/api/schedules/${scheduleId}/logs`)
                .then(r => r.json())
                .then(res => {
                    const data = res.data || res;
                    if ((res.code === 200) || res.success) {
                        window.currentExecModalState = {
                            scheduleId: scheduleId,
                            username: username,
                            isRunning: true,
                            history: data.history || [],
                            currentRun: data.current_run
                        };
                        populateExecModalHistoryOptions({ is_running: true, history: data.history }, 'current');
                    }
                })
                .catch(err => console.warn("获取任务历史失败:", err));

            // 主动启动任务：传 autoStart = true
            connectScheduleStream(scheduleId, true);
        }

        async function viewScheduleLogs(scheduleId, username) {
            openExecutionModalHelper(username, scheduleId);
            resetExecTerminalLogs();
            updateModalStatus('neutral', '正在获取运行记录...');

            const selectContainer = document.getElementById("exec_modal_history_select_modern");
            if (selectContainer) {
                selectContainer.innerHTML = `<div class="select-search-trigger" style="opacity:0.6;"><span class="select-search-value">加载中...</span></div>`;
            }

            try {
                const resp = await fetch(`/api/schedules/${scheduleId}/logs`);
                const res = await resp.json();
                const data = res.data || res;
                const isSuccess = (res.code === 200) || res.success;

                if (isSuccess && data) {
                    window.currentExecModalState = {
                        scheduleId: scheduleId,
                        username: username,
                        isRunning: Boolean(data.is_running),
                        history: data.history || [],
                        currentRun: data.current_run
                    };

                    if (data.is_running) {
                        populateExecModalHistoryOptions(data, 'current');
                        updateModalStatus('running', '正在执行中...');
                        resetExecTerminalLogs();
                        // 移除前置手动 forEach 渲染，由 connectScheduleStream 统一负责历史回放和实时日志，从源头杜绝双重打印
                        appendExecModalLog(new Date().toLocaleTimeString(), "INFO", "正在接入实时打卡控制台，同步任务进度...");
                        connectScheduleStream(scheduleId, false);
                    } else if (data.history && data.history.length > 0) {
                        const latest = data.history[0];
                        populateExecModalHistoryOptions(data, latest.id);
                        renderHistoryStepLogs(latest);
                    } else {
                        populateExecModalHistoryOptions(data, 'none');
                        updateModalStatus('neutral', '暂无记录');
                        appendExecModalLog(new Date().toLocaleTimeString(), "INFO", "该任务暂无历史运行记录。您可以点击列表上的【立即执行】启动打卡。");
                    }
                } else {
                    updateModalStatus('failed', '加载失败');
                    appendExecModalLog(new Date().toLocaleTimeString(), "ERROR", `获取记录失败: ${res.message || '未知错误'}`);
                }
            } catch (err) {
                console.error("加载运行日志出错:", err);
                updateModalStatus('failed', '网络异常');
                appendExecModalLog(new Date().toLocaleTimeString(), "ERROR", `网络请求异常: ${err}`);
            }
        }

        function appendExecModalLog(timeStr, level, msg, stepId = null) {
            const logsEl = document.getElementById("execTerminalLogs");
            const container = document.getElementById("execTerminalContainer");
            if (!logsEl || !container) return;

            // 严格去重逻辑：防止因双重调用、历史回放或 SSE 闪断重连导致日志重复输出
            if (stepId !== null && stepId !== undefined) {
                const sIdStr = String(stepId);
                if (currentExecModalStepIds.has(sIdStr)) {
                    return;
                }
                currentExecModalStepIds.add(sIdStr);
            } else if (timeStr && msg) {
                const fp = `${timeStr}|${(level || 'INFO').toUpperCase()}|${msg}`;
                if (currentExecModalStepFingerprints.has(fp)) {
                    return;
                }
                currentExecModalStepFingerprints.add(fp);
            }

            const row = document.createElement("div");
            row.style.display = "flex";
            row.style.alignItems = "baseline";
            row.style.gap = "10px";
            row.style.marginBottom = "4px";
            row.style.wordBreak = "break-all";

            let t = timeStr || new Date().toLocaleTimeString();
            if (t.includes(" ")) {
                const parts = t.split(" ");
                t = parts[parts.length - 1];
            }
            let levelHtml = "";
            let msgColor = "#cbd5e1";

            switch ((level || "INFO").toUpperCase()) {
                case "SUCCESS":
                    levelHtml = `<span style="color:#4ade80; font-weight:600; min-width:68px; flex-shrink:0;">[SUCCESS]</span>`;
                    msgColor = "#86efac";
                    break;
                case "ERROR":
                    levelHtml = `<span style="color:#f87171; font-weight:600; min-width:68px; flex-shrink:0;">[ERROR]</span>`;
                    msgColor = "#fca5a5";
                    break;
                case "WARNING":
                case "WARN":
                    levelHtml = `<span style="color:#fbbf24; font-weight:600; min-width:68px; flex-shrink:0;">[WARN]</span>`;
                    msgColor = "#fde68a";
                    break;
                default:
                    levelHtml = `<span style="color:#38bdf8; font-weight:600; min-width:68px; flex-shrink:0;">[INFO]</span>`;
                    msgColor = "#cbd5e1";
                    break;
            }

            row.innerHTML = `
                <span style="color:#64748b; font-size:12px; min-width:66px; user-select:none; flex-shrink:0;">${t}</span>
                ${levelHtml}
                <span style="color:${msgColor}; flex:1;">${escapeHtml(msg)}</span>
            `;

            logsEl.appendChild(row);
            container.scrollTop = container.scrollHeight;
        }

        function copyExecLogs() {
            const logsEl = document.getElementById("execTerminalLogs");
            if (!logsEl) return;
            const text = logsEl.innerText.trim();
            if (!text) {
                if (typeof showToast === "function") showToast("当前没有可复制的日志", "warning");
                else alert("当前没有可复制的日志");
                return;
            }
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text).then(() => {
                    if (typeof showToast === "function") showToast("日志已成功复制到剪贴板！", "success");
                    else alert("日志已成功复制到剪贴板！");
                }).catch(() => {
                    fallbackCopy(text);
                });
            } else {
                fallbackCopy(text);
            }
        }

        function fallbackCopy(text) {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            document.body.appendChild(ta);
            ta.focus();
            ta.select();
            try {
                document.execCommand("copy");
                if (typeof showToast === "function") showToast("日志已成功复制到剪贴板！", "success");
                else alert("日志已成功复制到剪贴板！");
            } catch (e) {
                if (typeof showToast === "function") showToast("复制失败，请手动选中文本复制", "error");
                else alert("复制失败，请手动选中文本复制");
            }
            document.body.removeChild(ta);
        }

        function clearExecLogs() {
            const logsEl = document.getElementById("execTerminalLogs");
            if (logsEl) logsEl.innerHTML = "";
            if (typeof showToast === "function") showToast("终端日志已清屏", "info");
        }

        function closeExecModal() {
            if (typeof closeModal === "function") {
                closeModal('executionModal');
            } else {
                const modal = document.getElementById("executionModal");
                if (modal) modal.classList.remove('active');
                if (typeof unlockBodyScroll === "function") unlockBodyScroll();
            }
            if (window.currentExecModalEventSource) {
                window.currentExecModalEventSource.close();
                window.currentExecModalEventSource = null;
            }
            loadSchedules();
        }

        async function syncAllTermProgress() {
            const btn = document.getElementById("btnSyncTermProgress");
            const originHtml = btn ? btn.innerHTML : '';
            if (btn) {
                btn.disabled = true;
                btn.innerHTML = `<span style="width:12px;height:12px;display:inline-block;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;animation:pulse 1s infinite;margin-right:4px;"></span><span>正在同步...</span>`;
            }
            try {
                if (typeof showToast === "function") showToast("正在向云运动同步所有账户学期进度，请稍候...", "info");
                const resp = await fetch("/api/schedules/sync_term_progress", { method: "POST" });
                const res = await resp.json();
                if (res.success) {
                    loadSchedules();
                    showSyncResultModal(res);
                } else {
                    if (typeof showToast === "function") showToast("同步失败: " + res.message, "error");
                    else alert("同步失败: " + res.message);
                }
            } catch (err) {
                console.error("同步学期进度异常:", err);
                if (typeof showToast === "function") showToast("网络异常: " + err, "error");
            } finally {
                if (btn) {
                    btn.disabled = false;
                    btn.innerHTML = originHtml;
                }
            }
        }

        function showSyncResultModal(data) {
            const successBadge = document.getElementById('syncResSuccessBadge');
            const failedBadge = document.getElementById('syncResFailedBadge');
            const failedContainer = document.getElementById('syncResFailedContainer');
            const failedList = document.getElementById('syncResFailedList');
            const allSuccessTip = document.getElementById('syncResAllSuccessTip');

            if (successBadge) successBadge.innerText = `成功 ${data.synced_count || 0} 人`;
            if (failedBadge) failedBadge.innerText = `失败 ${data.failed_count || 0} 人`;

            if (data.failed_count > 0 && data.failed_details && data.failed_details.length > 0) {
                if (allSuccessTip) allSuccessTip.style.display = 'none';
                if (failedContainer) failedContainer.style.display = 'block';
                if (failedList) {
                    failedList.innerHTML = data.failed_details.map(item => `
                        <div style="padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06); font-size: 12px; display: flex; align-items: flex-start; justify-content: space-between; gap: 8px;">
                            <span style="font-weight: 600; color: #fff; min-width: 70px; flex-shrink: 0;">${escapeHtml(item.username)}</span>
                            <span style="color: #fca5a5; flex: 1; text-align: right; word-break: break-all;">${escapeHtml(item.reason)}</span>
                        </div>
                    `).join('');
                }
                if (typeof showToast === "function") showToast(`同步完成：${data.synced_count} 人成功，${data.failed_count} 人失败`, "warning");
            } else {
                if (failedContainer) failedContainer.style.display = 'none';
                if (allSuccessTip) allSuccessTip.style.display = 'block';
                if (typeof showToast === "function") showToast(data.message || "学期进度全部同步成功！", "success");
            }

            openModal('syncResultModal');
        }

        function escapeHtml(text) {
            if (!text) return "";
            return String(text)
                .replace(/&/g, "&amp;")
                .replace(/</g, "&lt;")
                .replace(/>/g, "&gt;")
                .replace(/"/g, "&quot;")
                .replace(/'/g, "&#039;");
        }
