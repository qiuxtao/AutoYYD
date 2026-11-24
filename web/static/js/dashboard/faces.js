/**
 * faces.js - 账号人脸照片管理、多文件上传与拖拽质检交互逻辑
 */

// 当前查看人脸的用户 ID
let currentFaceUserId = null;
// 待上传的文件列表
let pendingFaceFiles = [];

/**
 * 打开人脸管理模态框
 * @param {number} userId 
 * @param {string} username 
 */
function openFaceManager(userId, username) {
    currentFaceUserId = userId;
    document.getElementById('currentFaceUserId').value = userId;
    document.getElementById('faceModalUser').innerText = `(${username})`;

    // 重置上传控件与反馈
    resetFaceUploadForm();

    // 初始化拖拽事件监听（若尚未绑定）
    initFaceDropZone();

    // 打开模态框
    openModal('faceManagerModal');

    // 加载人脸列表
    loadUserFaces(userId);
}

/**
 * 初始化拖拽事件
 */
function initFaceDropZone() {
    const dropZone = document.getElementById('faceDropZone');
    if (!dropZone || dropZone.dataset.initialized) return;

    ['dragenter', 'dragover'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.style.borderColor = 'var(--primary, #007aff)';
            dropZone.style.background = 'rgba(0, 122, 255, 0.08)';
        }, false);
    });

    ['dragleave', 'dragend'].forEach(eventName => {
        dropZone.addEventListener(eventName, (e) => {
            e.preventDefault();
            e.stopPropagation();
            dropZone.style.borderColor = 'rgba(255, 255, 255, 0.15)';
            dropZone.style.background = 'rgba(255, 255, 255, 0.02)';
        }, false);
    });

    dropZone.addEventListener('drop', (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropZone.style.borderColor = 'rgba(255, 255, 255, 0.15)';
        dropZone.style.background = 'rgba(255, 255, 255, 0.02)';

        const dt = e.dataTransfer;
        if (dt && dt.files && dt.files.length > 0) {
            onFaceFilesSelected(dt.files);
        }
    }, false);

    dropZone.dataset.initialized = 'true';
}

/**
 * 重置上传控件与反馈
 */
function resetFaceUploadForm() {
    pendingFaceFiles = [];

    const fileInput = document.getElementById('faceFileInput');
    if (fileInput) fileInput.value = '';

    const selectedBar = document.getElementById('faceSelectedFilesBar');
    if (selectedBar) selectedBar.style.display = 'none';

    const chipsList = document.getElementById('selectedFilesChipsList');
    if (chipsList) chipsList.innerHTML = '';

    const submitBtn = document.getElementById('faceUploadSubmitBtn');
    if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.innerText = '立即统一质检并上传';
    }

    const dropZone = document.getElementById('faceDropZone');
    if (dropZone) {
        dropZone.style.borderColor = 'rgba(255, 255, 255, 0.15)';
        dropZone.style.background = 'rgba(255, 255, 255, 0.02)';
    }

    const feedback = document.getElementById('faceUploadFeedback');
    if (feedback) {
        feedback.style.display = 'none';
        feedback.innerHTML = '';
        feedback.style.background = 'transparent';
        feedback.style.border = 'none';
    }
}

/**
 * 文件选择或拖入事件 (支持多次追加添加与自动去重)
 * @param {FileList|Array} files 
 */
function onFaceFilesSelected(files) {
    if (!files || files.length === 0) return;

    // 过滤出图片格式
    const incoming = Array.from(files).filter(f => f.type.startsWith('image/'));
    if (incoming.length === 0) {
        showToast('请选择有效的图片文件 (JPG/PNG/WEBP)', 'warning');
        return;
    }

    // 每次选择后清空 input 的 value，确保下次点击即使选同一张图也能触发 onchange
    const fileInput = document.getElementById('faceFileInput');
    if (fileInput) fileInput.value = '';

    let addedCount = 0;
    let skippedDuplicate = 0;

    for (const f of incoming) {
        // 重复检测 (同名、同大小且最后修改时间一致视为同一张)
        const isDuplicate = pendingFaceFiles.some(
            p => p.name === f.name && p.size === f.size && p.lastModified === f.lastModified
        );
        if (isDuplicate) {
            skippedDuplicate++;
            continue;
        }

        pendingFaceFiles.push(f);
        addedCount++;
    }

    if (skippedDuplicate > 0 && addedCount === 0) {
        showToast(`已跳过 ${skippedDuplicate} 个重复的照片文件`, 'info');
    }

    renderPendingFaceFiles();
}

/**
 * 渲染待上传文件清单与芯片标签
 */
function renderPendingFaceFiles(hideFeedback = true) {
    const selectedBar = document.getElementById('faceSelectedFilesBar');
    const chipsList = document.getElementById('selectedFilesChipsList');
    const countBadge = document.getElementById('selectedFilesCountBadge');
    const submitBtn = document.getElementById('faceUploadSubmitBtn');
    const feedback = document.getElementById('faceUploadFeedback');

    if (hideFeedback && feedback) feedback.style.display = 'none';

    if (!pendingFaceFiles || pendingFaceFiles.length === 0) {
        if (selectedBar) selectedBar.style.display = 'none';
        if (chipsList) chipsList.innerHTML = '';
        return;
    }

    if (selectedBar) selectedBar.style.display = 'flex';
    if (countBadge) countBadge.innerText = `待审核 ${pendingFaceFiles.length} 张`;
    if (submitBtn) {
        submitBtn.innerText = `立即统一质检并上传 (${pendingFaceFiles.length} 张)`;
    }

    if (chipsList) {
        chipsList.innerHTML = '';
        pendingFaceFiles.forEach((file, idx) => {
            const chip = document.createElement('div');
            chip.style.cssText = `
                display: inline-flex;
                align-items: center;
                gap: 6px;
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 4px;
                padding: 3px 8px;
                font-size: 11px;
                color: var(--text-primary);
                max-width: 100%;
                word-break: break-all;
            `;

            const nameSpan = document.createElement('span');
            nameSpan.style.cssText = 'overflow:hidden; text-overflow:ellipsis; white-space:nowrap;';
            nameSpan.innerText = `${file.name} (${(file.size / 1024).toFixed(0)}KB)`;
            nameSpan.title = file.name;

            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.style.cssText = `
                background: transparent;
                border: none;
                color: var(--text-muted);
                cursor: pointer;
                font-size: 14px;
                line-height: 1;
                padding: 0 2px;
                margin-left: 2px;
            `;
            removeBtn.innerText = '×';
            removeBtn.title = '移除此文件';
            removeBtn.onmouseover = () => removeBtn.style.color = '#dc3545';
            removeBtn.onmouseout = () => removeBtn.style.color = 'var(--text-muted)';
            removeBtn.onclick = (e) => {
                e.stopPropagation();
                removePendingFaceFile(idx);
            };

            chip.appendChild(nameSpan);
            chip.appendChild(removeBtn);
            chipsList.appendChild(chip);
        });
    }
}

/**
 * 移除某张待上传的照片
 * @param {number} idx 
 */
function removePendingFaceFile(idx) {
    if (idx >= 0 && idx < pendingFaceFiles.length) {
        pendingFaceFiles.splice(idx, 1);
        renderPendingFaceFiles();
    }
}

function getFaceSceneMeta(sceneType) {
    if (sceneType === 'morning') {
        return {
            value: 'morning',
            label: '☀️ 白天',
            style: 'background:rgba(251,191,36,0.18); color:#fbbf24; border:1px solid rgba(251,191,36,0.35);'
        };
    }
    if (sceneType === 'night') {
        return {
            value: 'night',
            label: '🌙 夜间',
            style: 'background:rgba(129,140,248,0.18); color:#818cf8; border:1px solid rgba(129,140,248,0.35);'
        };
    }
    return {
        value: '',
        label: '未分类',
        style: 'background:rgba(59,130,246,0.16); color:#60a5fa; border:1px solid rgba(59,130,246,0.35);'
    };
}

async function updateFaceScene(userId, faceId, sceneType) {
    try {
        const resp = await fetch(`/api/users/${userId}/faces/${faceId}/scene`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ scene_type: sceneType })
        });
        const res = await resp.json();
        if (resp.ok && res.success) {
            const meta = getFaceSceneMeta(res.scene_type || sceneType);
            showToast(`已切换为「${meta.label}」`, 'success');
            await loadUserFaces(userId);
        } else {
            showToast(res.message || '更新照片标签失败', 'error');
        }
    } catch (err) {
        showToast('请求失败: ' + err.message, 'error');
    }
}

/**
 * 加载用户人脸照片列表
 * @param {number} userId 
 */
async function loadUserFaces(userId) {
    const listSection = document.getElementById('faceListSection');
    const loadingEl = document.getElementById('faceListLoading');
    const emptyEl = document.getElementById('faceEmptyState');
    const gridEl = document.getElementById('faceCardsGrid');
    const sceneGrids = Object.fromEntries(Array.from(gridEl.querySelectorAll('[data-face-scene]'), grid => [grid.dataset.faceScene, grid]));
    const countBadge = document.getElementById('faceSceneCounts');
    const uploadContainer = document.getElementById('faceUploadContainer');

    if (listSection) listSection.style.display = 'block';
    loadingEl.style.display = 'block';
    if (emptyEl) emptyEl.style.display = 'none';
    countBadge.style.display = 'none';
    for (const grid of Object.values(sceneGrids)) {
        grid.replaceChildren();
        grid.parentElement.hidden = true;
    }

    try {
        const resp = await fetch(`/api/users/${userId}/faces`);
        const data = await resp.json();

        loadingEl.style.display = 'none';

        if (!data.success) {
            if (listSection) listSection.style.display = 'none';
            showToast(data.message || '加载人脸失败', 'error');
            return;
        }

        const faces = data.faces || [];
        const morningPool = data.morning_count ?? faces.filter(f => f.file_exists !== false && f.is_qualified && f.scene_type === 'morning').length;
        const nightPool = data.night_count ?? faces.filter(f => f.file_exists !== false && f.is_qualified && f.scene_type === 'night').length;
        const sceneCounts = `白天 ${morningPool} 张 · 夜间 ${nightPool} 张`;
        const badgeClass = morningPool || nightPool ? 'badge badge-success' : 'badge badge-neutral';
        countBadge.innerText = sceneCounts;
        countBadge.className = badgeClass;
        countBadge.style.display = '';

        const rowBadge = document.getElementById(`user-face-badge-${userId}`);
        if (rowBadge) {
            rowBadge.innerText = sceneCounts;
            rowBadge.className = badgeClass;
        }

        // 上传区域常开，不限制总数量
        uploadContainer.style.display = 'block';

        if (faces.length === 0) {
            if (listSection) listSection.style.display = 'none';
            if (emptyEl) emptyEl.style.display = 'block';
            return;
        }

        if (listSection) listSection.style.display = 'block';

        // 渲染卡片
        faces.forEach(f => {
            const sceneGrid = sceneGrids[f.scene_type];
            if (!sceneGrid) return;
            const card = document.createElement('div');
            card.className = 'face-card';
            card.style.cssText = `
                background: rgba(255, 255, 255, 0.04);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                padding: 10px;
                display: flex;
                flex-direction: column;
                gap: 8px;
                transition: transform 0.2s, border-color 0.2s;
            `;

            // 图像预览
            const imgContainer = document.createElement('div');
            imgContainer.style.cssText = `
                width: 100%;
                height: 180px;
                border-radius: 6px;
                overflow: hidden;
                background: rgba(0, 0, 0, 0.3);
                display: flex;
                flex-direction: column;
                align-items: center;
                justify-content: center;
                cursor: pointer;
                position: relative;
            `;

            if (f.file_exists === false) {
                imgContainer.innerHTML = `
                    <div style="display:flex; flex-direction:column; align-items:center; gap:6px; color:#ff4d4f; padding:12px; text-align:center;">
                        <span style="font-size:28px;">⚠️</span>
                        <span style="font-size:12px; font-weight:bold;">物理文件丢失</span>
                        <span style="font-size:10px; color:var(--text-muted);">容器重建未挂载或文件被删除</span>
                    </div>
                `;
            } else {
                const img = document.createElement('img');
                img.src = f.preview_url;
                img.alt = f.filename;
                img.style.cssText = 'width: 100%; height: 100%; object-fit: cover;';
                img.onclick = () => window.open(f.preview_url, '_blank');
                img.onerror = () => {
                    img.style.display = 'none';
                    imgContainer.innerHTML = `
                        <div style="display:flex; flex-direction:column; align-items:center; gap:6px; color:#ff4d4f; padding:12px; text-align:center;">
                            <span style="font-size:28px;">⚠️</span>
                            <span style="font-size:12px; font-weight:bold;">图片读取失败</span>
                            <span style="font-size:10px; color:var(--text-muted);">物理文件不存在或无读取权限</span>
                        </div>
                    `;
                };
                imgContainer.appendChild(img);
            }

            // 指标信息
            const isPreprocessed = f.check_detail && f.check_detail.preprocessed;
            const origError = f.check_detail && f.check_detail.original_error;
            let badgeHtml = '';
            if (f.file_exists === false) {
                badgeHtml = `<span class="badge" style="font-size:10px; padding:1px 5px; background:rgba(255,77,79,0.2); color:#ff4d4f; border:1px solid rgba(255,77,79,0.4);">✖ 文件丢失</span>`;
            } else if (isPreprocessed) {
                badgeHtml = `<span class="badge" style="font-size:10px; padding:1px 5px; background:rgba(255,193,7,0.2); color:#ffc107; border:1px solid rgba(255,193,7,0.4);" title="原图未达标，经智能预处理后官方二次复检通过">预处理复检达标</span>`;
            } else {
                badgeHtml = `<span class="badge badge-success" style="font-size:10px; padding:1px 5px;">✔ 官方原图达标</span>`;
            }
            const origErrorNoteHtml = isPreprocessed && origError ? `
                <div style="color:#ffc107; font-size:10px; line-height:1.2; margin-top:2px;">⚠️ 原图报错: ${origError}</div>
            ` : '';
            const missingWarningHtml = (f.file_exists === false) ? `
                <div style="color:#ff4d4f; font-size:10px; line-height:1.3; margin-top:3px; background:rgba(255,77,79,0.1); border:1px solid rgba(255,77,79,0.25); border-radius:3px; padding:2px 4px;">
                    ⚠️ 文件丢失，打卡时将自动跳过。建议点击下方“删除照片”后重新上传。
                </div>
            ` : '';

            const sceneMeta = getFaceSceneMeta(f.scene_type);
            const faceBriText = (f.check_detail && f.check_detail.face_brightness != null)
                ? ` (人脸:${f.check_detail.face_brightness})`
                : '';

            const infoBox = document.createElement('div');
            infoBox.style.cssText = 'font-size: 11px; color: var(--text-secondary); line-height: 1.4; display:flex; flex-direction:column; gap:2px;';
            infoBox.innerHTML = `
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:2px; gap:4px; flex-wrap:wrap;">
                    ${badgeHtml}
                    <strong style="color:var(--text-primary);">${f.file_size_kb} KB</strong>
                </div>
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:2px; gap:4px;">
                    <span class="badge" style="font-size:10px; padding:1px 6px; ${sceneMeta.style}">${sceneMeta.label}</span>
                    <span style="font-size:10px; color:var(--text-muted);" title="核验抽取累计次数 (按最少使用优先轮换)">已用 ${f.use_count || 0} 次</span>
                </div>
                <div style="overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${f.filename}">文件: ${f.filename}</div>
                <div>分辨率: ${f.width}×${f.height} (比值 ${f.aspect_ratio})</div>
                <div>亮度: ${f.brightness}${faceBriText} | 对比度: ${f.contrast}</div>
                ${origErrorNoteHtml}
                ${missingWarningHtml}
                <div style="color:var(--text-muted); font-size:10px; margin-top:2px;">${f.created_at}</div>
            `;

            // 照片标签切换按钮组
            const sceneSwitchRow = document.createElement('div');
            sceneSwitchRow.style.cssText = 'display:grid; grid-template-columns:repeat(2, 1fr); gap:4px; margin-top:auto;';
            ['morning', 'night'].map(getFaceSceneMeta).forEach(opt => {
                const btn = document.createElement('button');
                btn.type = 'button';
                const active = sceneMeta.value === opt.value;
                btn.className = 'btn btn-secondary';
                btn.style.cssText = `padding:3px 4px; font-size:10px; border-radius:4px; ${active ? 'border-color:var(--primary); color:#fff; background:rgba(59,130,246,0.28); font-weight:600;' : 'opacity:0.75;'}`;
                btn.innerText = opt.label;
                btn.title = active ? `当前已设为${opt.label}` : `点击切换为${opt.label}`;
                btn.onclick = () => {
                    if (!active) updateFaceScene(userId, f.id, opt.value);
                };
                sceneSwitchRow.appendChild(btn);
            });

            // 删除按钮
            const delBtn = document.createElement('button');
            delBtn.className = 'btn btn-danger';
            delBtn.style.cssText = 'padding: 4px 8px; font-size: 11px;';
            delBtn.innerText = (f.file_exists === false) ? '清理失效记录' : '删除照片';
            delBtn.onclick = () => confirmDeleteFace(userId, f.id);

            card.appendChild(imgContainer);
            card.appendChild(infoBox);
            card.appendChild(sceneSwitchRow);
            card.appendChild(delBtn);
            sceneGrid.appendChild(card);
            sceneGrid.parentElement.hidden = false;
        });

    } catch (err) {
        loadingEl.style.display = 'none';
        showToast('请求人脸数据异常: ' + err.message, 'error');
    }
}

/**
 * 提交人脸照片上传与质检（逐张顺序上传，避免多图合并超过反向代理体积或超时限制）
 * @param {Event} e 
 */
async function handleFaceUpload(e) {
    e.preventDefault();
    if (!currentFaceUserId) return;
    if (!pendingFaceFiles || pendingFaceFiles.length === 0) {
        showToast('请先选择或拖入照片文件', 'warning');
        return;
    }

    const submitBtn = document.getElementById('faceUploadSubmitBtn');
    const feedback = document.getElementById('faceUploadFeedback');
    const filesToUpload = [...pendingFaceFiles];
    const totalCount = filesToUpload.length;

    submitBtn.disabled = true;
    feedback.style.display = 'block';
    feedback.style.background = 'rgba(0, 122, 255, 0.08)';
    feedback.style.border = '1px solid rgba(0, 122, 255, 0.2)';
    feedback.style.color = 'var(--text-primary)';

    const results = [];
    let successCount = 0;
    let failedCount = 0;
    const sceneSelectEl = document.getElementById('faceUploadSceneSelect');
    const selectedScene = sceneSelectEl ? sceneSelectEl.value : 'auto';

    try {
        for (let i = 0; i < totalCount; i++) {
            const file = filesToUpload[i];
            submitBtn.innerText = `正在逐一质检上传 (${i + 1} / ${totalCount} 张)...`;
            feedback.innerHTML = `正在质检第 <strong>${i + 1} / ${totalCount}</strong> 张照片 (<code>${file.name}</code>)，请稍候...`;

            const formData = new FormData();
            formData.append('files', file);
            formData.append('scene_type', selectedScene);

            try {
                const resp = await fetch(`/api/users/${currentFaceUserId}/faces/upload`, {
                    method: 'POST',
                    body: formData
                });
                const rawText = await resp.text();
                let res = null;
                try {
                    res = JSON.parse(rawText);
                } catch (_) {
                    const statusHint = resp.status === 413
                        ? '单张图片体积超出网关限制 (HTTP 413)，请压缩图片或调大 Nginx client_max_body_size'
                        : `网关或服务端返回非 JSON 响应 (HTTP ${resp.status})`;
                    results.push({
                        filename: file.name,
                        success: false,
                        reasons: [statusHint]
                    });
                    failedCount++;
                    continue;
                }

                const fileResults = res.results || [];
                if (fileResults.length > 0) {
                    fileResults.forEach(item => {
                        results.push(item);
                        if (item.success) {
                            successCount++;
                        } else {
                            failedCount++;
                        }
                    });
                } else if (res.success) {
                    successCount++;
                } else {
                    results.push({
                        filename: file.name,
                        success: false,
                        reasons: [res.message || '质检未通过']
                    });
                    failedCount++;
                }
            } catch (singleErr) {
                results.push({
                    filename: file.name,
                    success: false,
                    reasons: [`网络请求失败: ${singleErr.message}`]
                });
                failedCount++;
            }
        }

        submitBtn.disabled = false;
        submitBtn.innerText = '立即质检并上传';

        // 构建详细的每张结果列表
        let resultItemsHtml = '';
        results.forEach((item) => {
            if (item.success) {
                const preprocessBadge = item.preprocessed ? `
                    <span style="background:rgba(255, 193, 7, 0.2); color:#ffc107; border:1px solid rgba(255, 193, 7, 0.4); border-radius:3px; padding:1px 5px; font-size:10px; font-weight:normal; margin-left:4px;">
                        预处理复检达标
                    </span>
                ` : `
                    <span style="background:rgba(40, 167, 69, 0.2); color:#28a745; border:1px solid rgba(40, 167, 69, 0.4); border-radius:3px; padding:1px 5px; font-size:10px; font-weight:normal; margin-left:4px;">
                        ✔ 官方原图达标
                    </span>
                `;
                const origErrorHtml = (item.preprocessed && item.original_error) ? `
                    <div style="color:#ffc107; font-size:10px; margin-top:3px; margin-left:18px;">
                        ⚠️ 原图官方报错: <strong>${item.original_error}</strong> ➔ 已执行智能安全取景裁剪，经官方质量门二次严格复检通过！
                    </div>
                ` : '';
                const itemSceneMeta = getFaceSceneMeta(item.scene_type);
                const sceneBadge = `
                    <span style="${itemSceneMeta.style} border-radius:3px; padding:1px 5px; font-size:10px; font-weight:normal;">
                        ${itemSceneMeta.label}
                    </span>
                `;
                resultItemsHtml += `
                    <div style="margin-top:4px; padding:6px 8px; background:rgba(40, 167, 69, 0.08); border:1px solid rgba(40, 167, 69, 0.2); border-radius:4px; font-size:11px;">
                        <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
                            <span style="color:#28a745; font-weight:bold;">✔ 达标</span>
                            <strong style="color:var(--text-primary);">${item.filename}</strong>
                            ${preprocessBadge}
                            ${sceneBadge}
                            <span style="margin-left:auto; color:#28a745;">已压缩至 ${item.file_size_kb} KB</span>
                        </div>
                        ${origErrorHtml}
                    </div>
                `;
            } else if (item.is_duplicate) {
                const reasons = (item.reasons || []).join('； ');
                resultItemsHtml += `
                    <div style="margin-top:4px; padding:6px 8px; background:rgba(255, 193, 7, 0.1); border:1px solid rgba(255, 193, 7, 0.25); border-radius:4px; font-size:11px;">
                        <div style="display:flex; align-items:center; gap:8px;">
                            <span style="color:#ffc107; font-weight:bold;">⚠️ 重复跳过</span>
                            <strong style="color:var(--text-primary);">${item.filename}</strong>
                            <span style="margin-left:auto; color:var(--text-muted); font-size:10px;">SHA-256 去重拦截</span>
                        </div>
                        <div style="color:#ffc107; margin-top:2px; margin-left:16px;">${reasons}</div>
                    </div>
                `;
            } else {
                const reasons = (item.reasons || []).join('； ');
                resultItemsHtml += `
                    <div style="margin-top:4px; padding:6px 8px; background:rgba(220, 53, 69, 0.1); border:1px solid rgba(220, 53, 69, 0.2); border-radius:4px; font-size:11px;">
                        <div style="display:flex; align-items:center; gap:8px;">
                            <span style="color:#dc3545; font-weight:bold;">✖ 未达标</span>
                            <strong style="color:var(--text-primary);">${item.filename}</strong>
                        </div>
                        <div style="color:#dc3545; margin-top:2px; margin-left:16px;">原因: ${reasons}</div>
                    </div>
                `;
            }
        });

        const summaryMsg = `处理完成：成功 ${successCount} 张` + (failedCount > 0 ? `，未通过 ${failedCount} 张` : '');

        if (successCount > 0) {
            feedback.style.background = failedCount === 0 ? 'rgba(40, 167, 69, 0.12)' : 'rgba(255, 193, 7, 0.12)';
            feedback.style.border = failedCount === 0 ? '1px solid rgba(40, 167, 69, 0.3)' : '1px solid rgba(255, 193, 7, 0.3)';
            feedback.style.color = failedCount === 0 ? '#28a745' : '#ffc107';

            feedback.innerHTML = `
                <div style="font-weight:600; margin-bottom:4px;">
                    ${failedCount === 0 ? '🎉 全部照片质检通过并成功保存！' : `⚠️ 部分照片质检完成：成功 ${successCount} 张，未通过 ${failedCount} 张`}
                </div>
                ${resultItemsHtml}
            `;

            showToast(summaryMsg, failedCount === 0 ? 'success' : 'warning');

            // 已完成审核（无论通过或未通过），清空待审核队列并保留下方质检反馈结果
            pendingFaceFiles = [];
            renderPendingFaceFiles(false);

            // 刷新卡片列表与账号表格行徽章
            loadUserFaces(currentFaceUserId);
        } else {
            feedback.style.background = 'rgba(220, 53, 69, 0.12)';
            feedback.style.border = '1px solid rgba(220, 53, 69, 0.3)';
            feedback.style.color = '#dc3545';

            feedback.innerHTML = `
                <div style="font-weight:600;">⚠️ 人脸照片质检未通过：</div>
                ${resultItemsHtml}
                <div style="margin-top:6px; font-size:11px;">请更换或调整照片后重新选择上传。</div>
            `;
            showToast(summaryMsg, 'error');

            // 已完成审核，清空待审核队列，避免不合格废片残留在待审核区导致下次重复上传
            pendingFaceFiles = [];
            renderPendingFaceFiles(false);
        }
    } catch (err) {
        submitBtn.disabled = false;
        submitBtn.innerText = '立即质检并上传';

        feedback.style.background = 'rgba(220, 53, 69, 0.12)';
        feedback.style.border = '1px solid rgba(220, 53, 69, 0.3)';
        feedback.style.color = '#dc3545';
        feedback.innerHTML = `上传请求异常: ${err.message}`;
        showToast('请求异常: ' + err.message, 'error');
    }
}

/**
 * 确认删除照片
 * @param {number} userId 
 * @param {number} faceId 
 */
function confirmDeleteFace(userId, faceId) {
    showConfirmModal(
        '确认删除人脸照片',
        '确定要删除这张人脸照片吗？删除后打卡将不会再使用该照片。',
        async () => {
            try {
                const resp = await fetch(`/api/users/${userId}/faces/${faceId}`, {
                    method: 'DELETE'
                });
                const res = await resp.json();
                if (res.success) {
                    showToast('人脸照片已删除', 'success');
                    loadUserFaces(userId);
                } else {
                    showToast(res.message || '删除失败', 'error');
                }
            } catch (err) {
                showToast('删除请求失败: ' + err.message, 'error');
            }
        }
    );
}
