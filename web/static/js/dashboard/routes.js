        // ================= Route Management =================
        async function loadRouteGroups() {
            const container = document.getElementById('routesTableContainer');
            if (!document.getElementById('routeGroupsTableBody')) {
                container.innerHTML = `
                    <table style="table-layout: fixed; width: 100%;">
                        <thead>
                            <tr>
                                <th style="width: 40%">路线文件 / 编组</th>
                                <th style="width: 8%">耗时</th>
                                <th style="width: 9%">配速</th>
                                <th style="width: 9%">步频</th>
                                <th style="width: 8%">里程</th>
                                <th style="width: 26%">操作</th>
                            </tr>
                        </thead>
                        <tbody id="routeGroupsTableBody">
                            <tr><td colspan="6"><div class="empty-state">正在加载路线库数据...</div></td></tr>
                        </tbody>
                    </table>
                `;
            }
            const tbody = document.getElementById('routeGroupsTableBody');
            tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">正在加载路线库数据...</div></td></tr>';
            try {
                const res = await fetch('/api/route_groups');
                const result = await res.json();
                if (result.success) {
                    window.availableGroups = result.data.map(g => g.name);
                    if (result.data.length === 0) {
                        tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">尚未创建任何路线组文件夹</div></td></tr>';
                    } else {
                        let html = '';
                        result.data.forEach(g => {
                            const safeGroupName = safeJS(g.name);
                            html += `
                                <tr class="group-row" style="cursor: pointer; background-color: rgba(255,255,255,0.05);" onclick="toggleRouteGroupRows('${safeGroupName}')">
                                    <td data-label="路线组">
                                        <div style="display:flex; flex-direction:column; gap:4px;">
                                            <div style="display: flex; align-items: center; flex-wrap: wrap; gap: 8px;">
                                                <i class="fas fa-folder" id="route-icon-${safeGroupName}" style="color:#fbbf24; font-size:16px;"></i>
                                                <span style="font-size: 15px; font-weight: bold; color:var(--text-main); letter-spacing: 0.3px;">${g.name}</span>
                                                <span style="background:rgba(16,185,129,0.1); color:var(--success); padding:1px 10px; border-radius:12px; font-weight:500; font-size:11px; border:1px solid rgba(16,185,129,0.2);">
                                                    包含 ${g.count} 条路线
                                                </span>
                                            </div>
                                        </div>
                                    </td>
                                    <td data-label="耗时">-</td>
                                    <td data-label="配速">-</td>
                                    <td data-label="步频">-</td>
                                    <td data-label="里程">-</td>
                                    <td>
                                        <div class="action-cell" style="display:flex; gap:8px; flex-wrap:nowrap; overflow:visible;" onclick="event.stopPropagation();">
                                            <button class="btn btn-warning btn-sm" style="white-space:nowrap;" onclick="renameRouteGroup('${safeGroupName}')">重命名</button>
                                            <button class="btn btn-danger btn-sm" style="white-space:nowrap;" onclick="deleteRouteGroup('${safeGroupName}')">全组删除</button>
                                        </div>
                                    </td>
                                </tr>
                            `;
                            if (g.routes && g.routes.length > 0) {
                                g.routes.forEach(f => {
                                    const safeFileName = safeJS(f.filename);
                                    let durDisplay = "-";
                                    if (f.duration) durDisplay = Math.floor(f.duration) + "分" + Math.round((f.duration % 1) * 60) + "秒";
                                    let paceDisplay = "-";
                                    if (f.recode_pace) paceDisplay = Math.floor(f.recode_pace) + "'" + Math.round((f.recode_pace % 1) * 60).toString().padStart(2, '0') + '"';
                                    html += `
                                        <tr class="child-row route-child-${safeGroupName}" style="display: none; background-color: rgba(0,0,0,0.2);">
                                            <td data-label="路线文件" style="padding-left: 40px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">
                                                <i class="fas fa-map-marked-alt" style="color:var(--text-muted); margin-right:8px;"></i>
                                                ${f.filename} <span style="font-size:11px; color:var(--text-muted);">(${f.size_kb} KB)</span>
                                            </td>
                                            <td data-label="耗时">${durDisplay}</td>
                                            <td data-label="配速">${paceDisplay}</td>
                                            <td data-label="步频">${f.recode_cadence ? `<span style="font-size:13px">${f.recode_cadence}</span><span style="font-size:11px; color:var(--text-secondary)"> 步/分</span>` : '-'}</td>
                                            <td data-label="里程" style="color:var(--success);">${f.recode_mileage ? f.recode_mileage + ' km' : '-'}</td>
                                            <td>
                                                <div class="action-cell" style="display:flex; gap:8px; flex-wrap:nowrap; overflow:visible;" onclick="event.stopPropagation();">
                                                    <button class="btn btn-info btn-xs" style="white-space:nowrap;" onclick="previewRoute('${safeGroupName}', '${safeFileName}')">预览</button>
                                                    <button class="btn btn-warning btn-xs" style="white-space:nowrap;" onclick="renameRouteFile('${safeGroupName}', '${safeFileName}')">重命名</button>
                                                    <button class="btn btn-danger btn-xs" style="white-space:nowrap;" onclick="deleteRouteFile('${safeGroupName}', '${safeFileName}')">删除</button>
                                                </div>
                                            </td>
                                        </tr>
                                    `;
                                });
                            } else {
                                html += `
                                    <tr class="child-row route-child-${safeGroupName}" style="display: none; background-color: rgba(0,0,0,0.2);">
                                        <td colspan="6" style="text-align:center; padding-left: 40px; color:var(--text-muted);">此组内暂无路线 JSON 文件</td>
                                    </tr>
                                `;
                            }
                        });
                        tbody.innerHTML = html;
                    }

                    // Automatically update the options in schedule panels
                    updateScheduleRouteOptions(window.availableGroups || []);
                    // Also refresh schedules to handle "Deleted" state
                    loadSchedules();
                } else {
                    tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state" style="color:var(--danger)">加载失败: ${result.message}</div></td></tr>`;
                    window.availableGroups = [];
                }
            } catch (e) {
                console.error("加载路线库失败:", e);
                tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state" style="color:var(--danger)">网络异常: ${e}</div></td></tr>`;
                window.availableGroups = [];
            }
        }

        function updateScheduleRouteOptions(groupNames) {
            const routeData = groupNames.map(g => ({ id: g, name: g }));
            const addSel = document.getElementById('add_sched_route');
            const editSel = document.getElementById('edit_sched_route');

            // 更新或初始化添加界面的 ModernSelect
            if (addSel) {
                let addMs = ModernSelect.instances.get('add_sched_route_modern');
                if (!addMs) {
                    addMs = new ModernSelect('add_sched_route_modern', {
                        data: routeData,
                        originalSelect: addSel,
                        placeholder: '请选择路线组...'
                    });
                } else {
                    addMs.data = routeData;
                    addMs.init();
                }
            }

            // 更新或初始化编辑界面的 ModernSelect
            if (editSel) {
                let editMs = ModernSelect.instances.get('edit_sched_route_modern');
                if (!editMs) {
                    editMs = new ModernSelect('edit_sched_route_modern', {
                        data: routeData,
                        originalSelect: editSel,
                        placeholder: '请选择路线组...',
                        enableSearch: false,
                        fullScreenMobile: false
                    });
                } else {
                    editMs.data = routeData;
                    editMs.init();
                }
            }

            const options = groupNames.map(g => `<option value="${g}">${g}</option>`).join('');
            if (addSel) addSel.innerHTML = options;
            if (editSel) editSel.innerHTML = options;
        }

        function createRouteGroup() {
            showInputModal('建立新路线组', '路线组目录名:', '', async (name) => {
                try {
                    const res = await fetch('/api/route_groups', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ name })
                    });
                    const result = await res.json();
                    if (result.success) {
                        showToast('路线组创建成功！', 'success');
                        loadRouteGroups();
                    } else {
                        showAlert('创建失败: ' + result.message);
                    }
                } catch (e) {
                    showAlert('网络异常: ' + e);
                }
            });
        }

        async function previewCloudRoute(runId, mileage) {
            const userId = document.getElementById('current_history_user').value;
            const termVal = document.getElementById('historyTermSelect').value;
            const token = document.getElementById('current_history_token').value;
            try {
                const detailUrl = `/api/users/${userId}/history_detail?term_value=${encodeURIComponent(termVal)}&run_id=${encodeURIComponent(runId)}&token=${encodeURIComponent(token)}`;
                const res = await fetch(detailUrl);
                const result = await res.json();
                
                if (result.success && result.data && result.data.data && result.data.data.pointsList) {
                    const points = result.data.data.pointsList;
                    if (points.length === 0) {
                        showAlert("该云端记录没有有效的坐标点 (pointsList = 0)");
                        return;
                    }

                    const modal = ensureMapModal();

                    //绑定并显示入库按钮
                    const importBtn = document.getElementById('importInPreviewBtn');
                    if (importBtn) {
                        importBtn.style.display = 'block';
                        importBtn.onclick = () => promptSaveRoute(runId, mileage);
                    }
                    setDriftPreviewAvailability(false);

                    document.getElementById('mapPreviewTitle').innerText = "云端轨迹解密渲染中...";
                    modal.classList.add('active');

                    let latLngs = parsePointsToLatLngs(points);

                    document.getElementById('mapPreviewTitle').innerText = "云端记录 [" + runId + "] 轨迹概览";

                    setPreviewBaseRoute(latLngs, true);
                } else {
                    showAlert('无法读取该记录的路线详情或其为空（官方数据格式无 pointsList）');
                }
            } catch(e) {
                showAlert('网络异常：' + e);
            }
        }

        async function promptSaveRoute(runId, mileage) {
            try {
                const res = await fetch('/api/route_groups');
                const result = await res.json();
                if (result.success) {
                    if (result.data.length === 0) {
                        showAlert("现在还没有任何路线组！请先在【路线库管理】中创建一个组。");
                        return;
                    }

                    const groupData = result.data.map(g => ({ id: g.name, name: g.name }));
                    let ms = ModernSelect.instances.get('save_route_group_modern');
                    if (!ms) {
                        ms = new ModernSelect('save_route_group_modern', {
                            data: groupData,
                            originalSelect: document.getElementById('save_route_group_select'),
                            placeholder: '请选择目标路线组...',
                            enableSearch: false,
                            fullScreenMobile: false
                        });
                    } else {
                        ms.data = groupData;
                        ms.init();
                    }
                    
                    // 默认选择第一个
                    ms.setValue(groupData[0].id);

                    document.getElementById('save_route_run_id').value = runId;
                    document.getElementById('save_route_mileage').value = mileage;
                    openModal('saveRouteModal');
                } else {
                    showAlert("获取路线组失败: " + result.message);
                }
            } catch (e) {
                showAlert("网络异常: " + e);
            }
        }

        async function executeSaveRoute() {
            const groupName = document.getElementById('save_route_group_select').value;
            const runId = document.getElementById('save_route_run_id').value;
            const mileage = document.getElementById('save_route_mileage').value;

            const userId = document.getElementById('current_history_user').value;
            const termVal = document.getElementById('historyTermSelect').value;
            const token = document.getElementById('current_history_token').value;

            const btn = document.getElementById('save_route_btn');
            btn.innerHTML = '正在拉取写入...';
            btn.disabled = true;

            try {
                // Fetch the actual raw GPS nodes first
                const detailUrl = `/api/users/${userId}/history_detail?term_value=${encodeURIComponent(termVal)}&run_id=${encodeURIComponent(runId)}&token=${encodeURIComponent(token)}`;
                const detailRes = await fetch(detailUrl);
                const detailResult = await detailRes.json();

                if (!detailResult.success) {
                    showAlert("官方原始路线拉取/解密失败: " + detailResult.message);
                    return;
                }

                // Save it to our specific Route Group Route API
                const saveUrl = `/api/route_groups/${encodeURIComponent(groupName)}/save`;
                const saveRes = await fetch(saveUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        filename: `tasklist_${runId}.json`,
                        content: detailResult.data
                    })
                });
                const saveResult = await saveRes.json();
                if (saveResult.success) {
                    showToast("路线落盘保存成功！已入库。", 'success');
                    closeModal('saveRouteModal');
                } else {
                    showAlert("服务器落盘写入失败: " + saveResult.message);
                }
            } catch (e) {
                showAlert("流程异常: " + e);
            } finally {
                btn.innerHTML = '确定保存';
                btn.disabled = false;
            }
        }

        function toggleRouteGroupRows(groupName) {
            const rows = document.querySelectorAll('.route-child-' + groupName);
            const icon = document.getElementById('route-icon-' + groupName);
            let isExpanded = false;
            rows.forEach(row => {
                if (row.style.display === 'none') {
                    row.style.display = 'table-row';
                    isExpanded = true;
                } else {
                    row.style.display = 'none';
                }
            });
            if (isExpanded) {
                icon.classList.remove('fa-folder');
                icon.classList.add('fa-folder-open');
            } else {
                icon.classList.remove('fa-folder-open');
                icon.classList.add('fa-folder');
            }
        }

        function renameRouteGroup(oldName) {
            showInputModal('路线组重命名', `将路线组 ${oldName} 重命名为:`, oldName, async (newName) => {
                if (newName === oldName) return;
                try {
                    const res = await fetch(`/api/route_groups/${encodeURIComponent(oldName)}/rename_group`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ new_name: newName })
                    });
                    const result = await res.json();
                    if (result.success) {
                        showToast('路线组重命名成功', 'success');
                        loadRouteGroups();
                        // Hard refresh to reload mapping inside Schedule table
                        setTimeout(() => window.location.reload(), 800);
                    } else {
                        showAlert("重命名失败: " + result.message);
                    }
                } catch (e) {
                    showAlert("网络异常: " + e);
                }
            });
        }

        async function reloadGroupViewAfterOperation(groupName) {
            loadRouteGroups();
        }

        function renameRouteFile(groupName, filename) {
            showInputModal('路线重命名', `将 ${filename} 重命名为:`, filename, async (newName) => {
                if (newName === filename) return;
                try {
                    const res = await fetch(`/api/route_groups/${encodeURIComponent(groupName)}/${encodeURIComponent(filename)}/rename`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ new_name: newName })
                    });
                    const result = await res.json();
                    if (result.success) {
                        showToast('路线重命名成功', 'success');
                        reloadGroupViewAfterOperation(groupName);
                    } else {
                        showAlert("重命名失败: " + result.message);
                    }
                } catch (e) {
                    showAlert("网络异常: " + e);
                }
            });
        }

