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
        
        function toggleGroupRows(groupId) {
            const rows = document.querySelectorAll('.child-' + groupId);
            const icon = document.getElementById('icon-' + groupId);
            let isExpanded = false;
            rows.forEach(r => {
                if (r.style.display === 'none') {
                    r.style.display = 'table-row';
                    if(icon) icon.className = 'fas fa-chevron-down';
                } else {
                    r.style.display = 'none';
                    if(icon) icon.className = 'fas fa-chevron-right';
                }
            });
        }
        
        function editGroup(groupId, groupName, time, route, delay, userIdsStr, runDaysStr, targetRunCount) {
            document.getElementById('edit_group_id').value = groupId;
            document.getElementById('edit_group_name').value = groupName !== 'null' && groupName !== 'undefined' ? groupName : '';
            document.getElementById('edit_sched_time').value = time;
            
            // 更新 ModernSelect 的值
            const ms = ModernSelect.instances.get('edit_sched_route_modern');
            if (ms) {
                ms.setValue(route);
            } else {
                document.getElementById('edit_sched_route').value = route;
            }
            
            document.getElementById('edit_sched_delay').value = delay;
            document.getElementById('edit_sched_target_count').value = targetRunCount || 0;
            
            const userIds = JSON.parse(decodeURIComponent(userIdsStr));
            document.querySelectorAll('.edit-group-user-cb').forEach(cb => {
                cb.checked = userIds.includes(parseInt(cb.value));
            });

            if (runDaysStr === 'undefined' || runDaysStr === null || runDaysStr === '') {
                runDaysStr = '1,2,3,4,5,6,7';
            }
            const runDays = runDaysStr.split(',');
            document.querySelectorAll('.edit-group-rundays-cb').forEach(cb => {
                cb.checked = runDays.includes(cb.value);
            });

            openModal('editScheduleModal');
        }

        /**
         * ModernSelect - 现代感的高性能可搜索选择器
         */

        async function loadSchedules() {
            const tbody = document.getElementById('schedulesTableBody');
            if (!tbody) return;

            try {
                const res = await fetch('/api/schedules');
                const result = await res.json();
                if (result.success) {
                    if (result.data.length === 0) {
                        tbody.innerHTML = '<tr><td colspan="4"><div class="empty-state">尚未创建任何调度规则</div></td></tr>';
                    } else {
                        const groups = {};
                        result.data.forEach(s => {
                            const key = s.group_id || `${s.target_time}-${s.route_type}-${s.random_delay_minutes}`;
                            if (!groups[key]) {
                                groups[key] = {
                                    group_id: s.group_id,
                                    group_name: s.group_name,
                                    target_time: s.target_time,
                                    route_type: s.route_type,
                                    random_delay_minutes: s.random_delay_minutes,
                                    run_days: s.run_days || '1,2,3,4,5,6,7',
                                    target_run_count: s.target_run_count || 0,
                                    tasks: []
                                };
                            }
                            groups[key].tasks.push(s);
                        });
                        
                        let html = '';
                        Object.values(groups).forEach(group => {
                            const userIdsEncoded = encodeURIComponent(JSON.stringify(group.tasks.map(t => t.user_id)));
                            const safeGroupId = safeJS(group.group_id);
                            const safeGroupName = safeJS(group.group_name);
                            const safeRouteType = safeJS(group.route_type);
                            const safeTime = safeJS(group.target_time);
                            const safeRunDays = safeJS(group.run_days);

                            const isMissing = window.availableGroups && !window.availableGroups.includes(group.route_type);
                            const routeDisplay = isMissing ? `<span style="text-decoration:line-through;">${group.route_type}</span>(丢失)` : `${group.route_type}`;
                            
                            const activeTasksCount = group.tasks.filter(t => t.user_is_active).length;
                            const targetRunsDisplay = group.target_run_count > 0 ? `<span style="color:#f59e0b; background:rgba(245,158,11,0.05); padding:0 4px; border-radius:4px;"><i class="fas fa-flag" style="margin-right:4px; opacity:0.7;"></i>目标 ${group.target_run_count} 次</span>` : '';

                            html += `
                                <tr class="group-row" style="cursor: pointer; background-color: rgba(255,255,255,0.05);" onclick="toggleGroupRows('${safeGroupId}')">
                                    <td data-label="任务组" style="vertical-align: middle;">
                                        <div style="display:flex; flex-direction:column; gap:4px;">
                                            <div style="display: flex; align-items: center; flex-wrap: wrap; gap: 8px;">
                                                <i class="fas fa-chevron-right" id="icon-${safeGroupId}" style="margin-right: 2px; width: 14px;"></i>
                                                <span style="font-size: 15px; font-weight: bold; color:var(--text-main);">${group.group_name || '未命名任务组'}</span>
                                                <span style="background:rgba(59,130,246,0.1); color:var(--primary); padding:1px 10px; border-radius:12px; font-weight:500; font-size:11px; border:1px solid rgba(59,130,246,0.2);">
                                                    包含 ${activeTasksCount} 个活跃账户
                                                </span>
                                            </div>
                                            <div style="font-size: 12px; margin-left:24px; color:var(--text-muted); display:flex; align-items:center; gap:12px; margin-top:2px;">
                                                <span style="color:var(--primary); font-weight: 600; background:rgba(59,130,246,0.05); padding:0 4px; border-radius:4px;">${group.target_time}</span>
                                                <span><i class="far fa-clock" style="margin-right:4px; opacity:0.7;"></i>${group.random_delay_minutes}分钟缓冲</span>
                                                ${targetRunsDisplay}
                                                <span style="opacity:0.8;"><i class="fas fa-road" style="margin-right:4px; opacity:0.7;"></i>${routeDisplay}</span>
                                            </div>
                                        </div>
                                    </td>
                                    <td data-label="上次状态" style="vertical-align: middle;">-</td>
                                    <td data-label="结束时间" style="vertical-align: middle;">-</td>
                                    <td style="vertical-align: middle;">
                                        <div style="display:flex; gap:8px; flex-wrap:wrap; align-items: center;" onclick="event.stopPropagation();">
                                            <button type="button" class="btn btn-warning btn-sm" style="white-space:nowrap;" onclick="editGroup('${safeGroupId}', '${safeGroupName}', '${safeTime}', '${safeRouteType}', ${group.random_delay_minutes}, '${userIdsEncoded}', '${safeRunDays}', ${group.target_run_count})">编辑组</button>
                                            <form id="delete-group-${safeGroupId}" action="/schedules/delete_group" method="POST" style="margin:0;">
                                                <input type="hidden" name="group_id" value="${group.group_id}">
                                                <button type="button" class="btn btn-danger btn-sm" style="white-space:nowrap;" onclick="showConfirmModal('确认删除', '确定要彻底删除该任务组吗？此操作不可恢复。', () => document.getElementById('delete-group-${safeGroupId}').submit())">全组删除</button>
                                            </form>
                                        </div>
                                    </td>
                                </tr>
                            `;
                            
                            group.tasks.forEach(s => {
                                let statusBadge = `<span class="badge badge-neutral">${s.last_run_status}</span>`;
                                if (s.last_run_status === 'Success') statusBadge = '<span class="badge badge-success">Completed</span>';
                                else if (s.last_run_status === 'Failed') statusBadge = '<span class="badge badge-error">Failed</span>';
                                
                                html += `
                                <tr class="child-row child-${safeGroupId}" style="display: none; background-color: rgba(0,0,0,0.2);">
                                    <td data-label="账户" style="padding-left: 40px; vertical-align: middle;">
                                        <div style="display:flex; align-items:center;">
                                            <label class="switch" style="margin-bottom:0;">
                                                <input type="checkbox" ${s.is_active ? 'checked' : ''} onchange="toggleTaskActive(${s.id}, this)">
                                                <span class="slider"></span>
                                            </label>
                                            <span style="margin-left: 10px; ${!s.user_is_active ? 'color: var(--text-muted); text-decoration: line-through;' : ''}">${s.username}</span>
                                            ${!s.user_is_active ? '<span style="background:rgba(239,68,68,0.1); color:var(--error); border: 1px solid rgba(239,68,68,0.2); padding: 2px 6px; border-radius: 8px; font-size: 10px; font-weight: 500; margin-left: 8px;">已关闭</span>' : ''}
                                        </div>
                                    </td>
                                    <td data-label="上次状态" style="vertical-align: middle;">${statusBadge}</td>
                                    <td data-label="结束时间" class="log-time" style="vertical-align: middle;">${s.last_run_time}</td>
                                    <td style="vertical-align: middle;">
                                        <div style="display:flex; gap:8px; align-items: center;" onclick="event.stopPropagation();">
                                            <form action="/runs/manual_trigger" method="POST" style="margin:0;">
                                                <input type="hidden" name="schedule_id" value="${s.id}">
                                                <button type="submit" class="btn btn-info btn-xs" title="立即无缓冲排队执行此人">立即执行</button>
                                            </form>
                                        </div>
                                    </td>
                                </tr>`;
                            });
                        });
                        tbody.innerHTML = html;
                    }
                } else {
                    tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state" style="color:var(--danger)">加载失败: ${result.message}</div></td></tr>`;
                }
            } catch (e) {
                console.error("加载任务列表失败:", e);
                tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state" style="color:var(--danger)">网络异常: ${e}</div></td></tr>`;
            }
        }

