import {$, node, notify} from '../shared/dom.js';
import {api, coursePath} from '../services/client.js';
import {state} from '../state/store.js';

export function folderRequest(path, method, body) {
  return api(path, {method, headers: {'Content-Type': 'application/json', 'X-Study-UI': 'folder'},
    ...(body === undefined ? {} : {body: JSON.stringify(body)})});
}

export class FolderCourseDialog {
  constructor(onComplete, onExisting) {
    this.dialog = $('folder-dialog');
    this.onComplete = onComplete;
    this.onExisting = onExisting;
    $('folder-close').onclick = () => this.close();
    this.dialog.addEventListener('cancel', event => { event.preventDefault(); this.close(); });
    $('folder-form').onsubmit = event => { event.preventDefault(); this.confirm(); };
    $('folder-retry').onclick = () => this.preview(this.action, this.courseId);
  }

  close() {
    if (this.confirming) return;
    this.sequence = (this.sequence || 0) + 1;
    this.cancelPreview();
    this.dialog.close();
  }

  cancelPreview() {
    if (this.token) folderRequest('/api/folders/previews/' + this.token, 'DELETE').catch(() => {});
    this.token = null;
  }

  async preview(action, courseId) {
    const sequence = this.sequence = (this.sequence || 0) + 1;
    this.cancelPreview();
    this.action = action;
    this.courseId = courseId;
    this.ready = false;
    this.syncing = action !== 'open';
    $('folder-title').textContent = {open: '打开课程文件夹', sync: '同步文件夹', rebind: '重新绑定文件夹'}[action];
    $('folder-status').textContent = action === 'sync' ? '正在扫描目录…' : '请在系统窗口中选择文件夹…';
    $('folder-name-row').hidden = this.syncing;
    $('folder-ai-note').hidden = $('folder-name-row').hidden;
    if (!this.syncing && !this.dialog.open) $('folder-name').value = '';
    $('folder-list').replaceChildren();
    $('folder-retry').hidden = true;
    $('folder-submit').disabled = true;
    if (!this.dialog.open) this.dialog.showModal();
    try {
      const value = await folderRequest('/api/folders/previews', 'POST',
        {action, ...(courseId ? {course_id: courseId} : {})});
      if (sequence !== this.sequence) {
        if (value.token) folderRequest('/api/folders/previews/' + value.token, 'DELETE').catch(() => {});
        return;
      }
      if (value.cancelled) return this.close();
      if (value.existing_course_id) {
        this.close();
        return this.onExisting(value.existing_course_id);
      }
      this.token = value.token;
      if (!this.syncing && !$('folder-name').value.trim()) $('folder-name').value = value.label;
      for (const file of value.files) {
        const row = node('label', 'folder-file');
        const box = node('input');
        box.type = 'checkbox';
        box.value = file.id;
        box.checked = Boolean(file.known);
        box.disabled = Boolean(file.known) || file.size == null;
        box.onchange = () => this.updateSubmit();
        const label = file.size == null ? '无法读取，需重试' : file.known ? '已纳入' : '新增';
        row.append(box, node('span', '', file.relative), node('small', 'muted', label));
        $('folder-list').append(row);
      }
      if (value.missing.length) {
        $('folder-list').append(node('p', 'muted', '未找到：' + value.missing.join('、')));
      }
      const additions = value.files.filter(file => !file.known && file.size != null);
      if (additions.length) {
        const all = node('button', 'quiet', '选中所有新增资料');
        all.type = 'button';
        all.onclick = () => {
          for (const box of $('folder-list').querySelectorAll('input:not(:disabled)')) box.checked = true;
          this.updateSubmit();
        };
        $('folder-list').prepend(all);
      }
      $('folder-status').textContent = value.files.length || value.missing.length
        ? '「' + value.label + '」 · 勾选要纳入的新增资料。已纳入资料将在确认后同步。'
        : '没有找到可导入的资料。';
      this.ready = true;
      this.updateSubmit();
    } catch (error) {
      if (sequence !== this.sequence) return;
      $('folder-status').textContent = error.message;
      $('folder-retry').hidden = false;
    }
  }

  updateSubmit() {
    $('folder-submit').disabled = !this.ready || this.confirming ||
      (!this.syncing && !$('folder-list').querySelector('input:checked'));
  }

  async confirm() {
    if (this.confirming || !this.token) return;
    const token = this.token;
    this.token = null;
    this.confirming = true;
    this.updateSubmit();
    $('folder-close').disabled = true;
    $('folder-list').inert = true;
    $('folder-status').textContent = '正在校验并建立资料索引…';
    try {
      const files = [...$('folder-list').querySelectorAll('input:checked')].map(box => box.value);
      const value = await folderRequest('/api/folders/previews/' + token + '/confirm', 'POST',
        {name: $('folder-name').value.trim() || null, files, mode: state.agentMode});
      if (value.course_id) {
        await this.onComplete(value.course_id);
        if (value.overview_notice) notify(value.overview_notice, true);
      }
      if (value.failures.length || !value.course_id) {
        $('folder-status').textContent = value.course_id ? '已保存可用资料。失败项可以重新扫描并重试。' : '没有成功纳入资料。';
        $('folder-list').replaceChildren(...value.failures.map(item => node('p', 'muted', item.relative + ' · ' + item.detail)));
        $('folder-retry').hidden = false;
        if (value.course_id) { this.action = 'sync'; this.courseId = value.course_id; }
      } else {
        this.dialog.close();
        notify(value.created ? '课程文件夹已打开。' : '文件夹已同步。');
      }
    } catch (error) {
      $('folder-status').textContent = error.message;
      $('folder-retry').hidden = false;
    } finally {
      this.confirming = false;
      this.ready = false;
      this.updateSubmit();
      $('folder-list').inert = false;
      $('folder-close').disabled = false;
    }
  }
}

export async function folderStatus(course) {
  return course.storage === 'folder' ? api(coursePath(course.id, 'folder')) : null;
}
