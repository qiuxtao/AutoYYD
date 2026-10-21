        // ================= Route Management =================
        window.allRouteGroupsData = [];
        window.currentSelectedRouteGroupName = null;

        function updateRouteGroupSelect(groups, selectedName) {
            const container = document.getElementById('route_group_select_modern');
            if (!container) return;

            if (!groups || groups.length === 0) {
                container.innerHTML = '<div class="select-search-trigger" style="opacity:0.6;"><span class="select-search-value">暂无路线组</span></div>';
                return;
            }

            const data = groups.map(g => ({
                id: g.name,
                name: `${g.name} (${g.count}条路线)`
            }));

            let ms = typeof ModernSelect !== 'undefined' && ModernSelect.instances ? ModernSelect.instances.get('route_group_select_modern') : null;
            if (!ms) {
                new ModernSelect('route_group_select_modern', {
                    data: data,
                    value: selectedName,
                    placeholder: '请选择路线组...',
                    enableSearch: false,
                    fullScreenMobile: false,
                    enableSort: false,
                    onSelect: (id) => {
                        onRouteChangeGroup(id);
                    }
                });
            } else {
                ms.data = data;
                ms.selectedValue = selectedName;
                ms.enableSort = false;
                ms.onSelect = (id) => onRouteChangeGroup(id);
                ms.init();
            }
        }

        function onRouteChangeGroup(groupName) {
            window.currentSelectedRouteGroupName = groupName;
            renderSelectedRouteGroup(groupName);
        }

        function renderSelectedRouteGroup(groupName) {
            const tbody = document.getElementById('routeGroupsTableBody');
            const actionsBar = document.getElementById('routeGroupActionsBar');
            if (!tbody) return;

            const group = (window.allRouteGroupsData || []).find(g => g.name === groupName);
            if (!group) {
                if (actionsBar) actionsBar.innerHTML = '';
                tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">未选择或不存在此路线组</div></td></tr>';
                return;
            }

            const safeGroupName = safeJS(group.name);
            if (actionsBar) {
                actionsBar.innerHTML = `
                    <button class="btn btn-warning btn-sm" style="white-space:nowrap;" onclick="renameRouteGroup('${safeGroupName}')">
                        重命名组
                    </button>
                    <button class="btn btn-danger btn-sm" style="white-space:nowrap;" onclick="deleteRouteGroup('${safeGroupName}')">
                        全组删除
                    </button>
                `;
            }

            if (!group.routes || group.routes.length === 0) {
                tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">此组内暂无路线 JSON 文件，可通过上方添加或上传</div></td></tr>';
                return;
            }

            let html = '';
            group.routes.forEach(f => {
                const safeFileName = safeJS(f.filename);
                let durDisplay = "-";
                if (f.duration) durDisplay = Math.floor(f.duration) + "分" + Math.round((f.duration % 1) * 60) + "秒";
                let paceDisplay = "-";
                if (f.recode_pace) paceDisplay = Math.floor(f.recode_pace) + "'" + Math.round((f.recode_pace % 1) * 60).toString().padStart(2, '0') + '"';

                html += `
                    <tr>
                        <td data-label="路线文件" style="vertical-align: middle;">
                            <div class="route-file-item" style="display:flex; align-items:center; justify-content:space-between; gap:10px; width:100%; min-width:0;">
                                <div style="display:flex; align-items:center; gap:8px; min-width:0; flex:1;">
                                    <i class="fas fa-map-marked-alt" style="color:var(--text-muted); flex-shrink:0;"></i>
                                    <span class="route-filename" style="font-weight:500; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; min-width:0;" title="${escapeHtml(f.filename)}">${escapeHtml(f.filename)}</span>
                                </div>
                                <span class="route-filesize" style="font-size:11px; color:var(--text-muted); background:rgba(255,255,255,0.06); padding:2px 7px; border-radius:6px; flex-shrink:0; white-space:nowrap;">${f.size_kb} KB</span>
                            </div>
                        </td>
                        <td data-label="耗时" style="vertical-align: middle;">${durDisplay}</td>
                        <td data-label="配速" style="vertical-align: middle;">${paceDisplay}</td>
                        <td data-label="步频" style="vertical-align: middle;">${f.recode_cadence ? `<span style="font-size:13px">${f.recode_cadence}</span><span style="font-size:11px; color:var(--text-secondary)"> 步/分</span>` : '-'}</td>
                        <td data-label="里程" style="vertical-align: middle; color:var(--success); font-weight:500;">${f.recode_mileage ? f.recode_mileage + ' km' : '-'}</td>
                        <td data-label="操作" style="vertical-align: middle;">
                            <div class="action-cell" style="display:flex; gap:8px; align-items: center;" onclick="event.stopPropagation();">
                                <button class="btn btn-info btn-xs" style="white-space:nowrap;" onclick="previewRoute('${safeGroupName}', '${safeFileName}')">预览</button>
                                <button class="btn btn-warning btn-xs" style="white-space:nowrap;" onclick="renameRouteFile('${safeGroupName}', '${safeFileName}')">重命名</button>
                                <button class="btn btn-danger btn-xs" style="white-space:nowrap;" onclick="deleteRouteFile('${safeGroupName}', '${safeFileName}')">删除</button>
                            </div>
                        </td>
                    </tr>
                `;
            });
            tbody.innerHTML = html;
        }

        async function loadRouteGroups() {
            const tbody = document.getElementById('routeGroupsTableBody');
            const actionsBar = document.getElementById('routeGroupActionsBar');
            if (!tbody) return;

            try {
                const res = await fetch('/api/route_groups');
                const result = await res.json();
                if (result.success) {
                    window.allRouteGroupsData = result.data || [];
                    window.availableGroups = window.allRouteGroupsData.map(g => g.name);

                    if (window.allRouteGroupsData.length === 0) {
                        updateRouteGroupSelect([], null);
                        if (actionsBar) actionsBar.innerHTML = '';
                        tbody.innerHTML = '<tr><td colspan="6"><div class="empty-state">尚未创建任何路线组文件夹，请点击右上角【添加路线组】</div></td></tr>';
                    } else {
                        // 保持选中
                        if (!window.currentSelectedRouteGroupName || !window.allRouteGroupsData.some(g => g.name === window.currentSelectedRouteGroupName)) {
                            window.currentSelectedRouteGroupName = window.allRouteGroupsData[0].name;
                        }

                        updateRouteGroupSelect(window.allRouteGroupsData, window.currentSelectedRouteGroupName);
                        renderSelectedRouteGroup(window.currentSelectedRouteGroupName);
                    }

                    updateScheduleRouteOptions(window.availableGroups || []);
                    if (typeof loadSchedules === 'function') {
                        loadSchedules();
                    }
                } else {
                    tbody.innerHTML = `<tr><td colspan="6"><div class="empty-state" style="color:var(--danger)">加载失败: ${result.message}</div></td></tr>`;
                    window.availableGroups = [];
                }
            } catch (e) {
                console.error("加载路线库失败:", e);
                tbody.innerHTML = `<tr><td colspan="6"><div class="empty-state" style="color:var(--danger)">网络异常: ${e}</div></td></tr>`;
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

