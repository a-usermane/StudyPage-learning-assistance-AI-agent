// Composition root: route coordination and wiring, with no reader or transport implementation.
import {$, notify} from './shared/dom.js';
import {api} from './services/client.js';
import {state} from './state/store.js';
import {Workspace} from './pages/workspace.js';
import {renderHomeCourses} from './pages/home.js';
import {Shell} from './components/shell.js';
import {FolderCourseDialog} from './components/folder-course.js';
import {UploadDialog} from './components/uploads.js';
import {installAgentSettings, refreshAgentStatus} from './services/agent-settings.js';
import {refreshExtensions} from './services/extensions.js';
import {installSettingsNavigation, showSettings, closeSettings} from './pages/settings.js';
import {showUsage} from './pages/usage.js';
import {installDesktop} from './components/desktop.js';

const openCourse = id => { location.hash = '#/courses/' + encodeURIComponent(id); };
let routeVersion = 0;
const workspace = new Workspace(() => refreshCourses());
const desktopReady = installDesktop(workspace);
const uploads = new UploadDialog(async (course, documentId) => {
  if (location.hash === '#/courses/' + course.id) {
    await workspace.load(course.id, documentId);
    shell.updateCommands();
  } else {
    preferredDocument = documentId;
    openCourse(course.id);
  }
}, () => refreshCourses());
const folderDialog = new FolderCourseDialog(async courseId => {
  await refreshCourses();
  if (location.hash === '#/courses/' + courseId) await workspace.load(courseId);
  else openCourse(courseId);
}, openCourse);
const syncFolder = () => { if (state.folder) folderDialog.preview('sync', state.course.id); };
$('folder-sync').onclick = syncFolder;
$('folder-rebind').onclick = () => { if (state.folder) folderDialog.preview('rebind', state.course.id); };
$('folder-refresh').onclick = () => { if (state.folder) workspace.load(state.course.id).catch(error => notify(error.message, true)); };
$('folder-offline').onclick = () => { if (state.folder) workspace.load(state.course.id, state.document?.id, !state.offlineSnapshot).catch(error => notify(error.message, true)); };
const shell = new Shell({
  newCourse: () => folderDialog.preview('open'),
  addFiles: () => { if (state.folder) syncFolder(); else if (state.course) uploads.open(state.course); },
  fit: () => workspace.zoom(1),
  getSelection: () => state.reader?.getSelectionContext()?.selected_text || workspace.selection.selection?.selected_text || ''
});
let preferredDocument;
$('retry-uploads').onclick = () => {
  if (state.course) uploads.open(state.course, state.failedUploads.get(state.course.id) || []);
};
async function refreshCourses() {
  state.courses = await api('/api/courses');
  shell.renderCourses(openCourse, state.course?.id);
  renderHomeCourses(openCourse);
}
let settingsOrigin = null, usageOrigin = '#/';
$('usage-button').onclick = () => { location.hash = location.hash==='#/usage' ? usageOrigin : '#/usage'; };
async function route() {
  const ticket = ++routeVersion;
  const hash = (location.hash || '#/').replace(/^#\/extensions\//, '#/settings/');
  if (location.hash && location.hash !== hash) history.replaceState(null, '', hash);
  const settings = hash.match(/^#\/settings(?:\/(models|prompts|skills|mcp|plugins))?(?:\/([a-z0-9-]+))?$/);
  const match = hash.match(/^#\/courses\/([a-f0-9]{32})$/);
  try {
    if (settings && (!settings[2] || settings[1] === 'plugins')) {
      if (!settingsOrigin) {
        settingsOrigin = !$('usage-page').hidden ? '#/usage' : state.course ? '#/courses/' + state.course.id : '#/';
        workspace.menu.reset();
        workspace.selection.clear();
        shell.showPage('settings');
      }
      await showSettings(settings[1], settings[2]);
      return;
    }
    const resume = settingsOrigin === hash && match && state.course?.id === match[1];
    closeSettings();
    settingsOrigin = null;
    if (hash==='#/usage') {
      if (state.course) usageOrigin = '#/courses/'+state.course.id;
      else if ($('settings-page').hidden) usageOrigin = '#/';
      workspace.menu.reset();
      workspace.selection.clear();
      shell.showPage('usage');
      await showUsage(usageOrigin);
    } else if (match) {
      shell.showPage('course');
      const documentId = preferredDocument; preferredDocument = undefined;
      if (resume) {
        workspace.composerInput.resize();
        workspace.controls();
        workspace.models.load(match[1]);
        document.dispatchEvent(new Event('layoutend'));
      } else await workspace.load(match[1], documentId);
      if (ticket !== routeVersion) return;
      shell.renderCourses(openCourse, match[1]);
      shell.updateCommands();
    } else {
      await workspace.leave();
      if (ticket !== routeVersion) return;
      shell.showPage('home');
      shell.renderCourses(openCourse, null);
    }
  } catch (error) {
    if (ticket !== routeVersion) return;
    notify(error.message, true);
    await workspace.leave(); shell.showPage('home');
    if (location.hash !== '#/') location.hash = '#/';
  }
}
window.addEventListener('hashchange', route);
(async () => {
  try {
    installAgentSettings();
    installSettingsNavigation(() => { location.hash = settingsOrigin || '#/'; });
    const [health] = await Promise.all([
      api('/api/health'), refreshCourses(), refreshAgentStatus(),
      refreshExtensions().catch(error => notify(error.message, true))
    ]);
    state.uploadLimit = health.upload_limit;
    await route();
  } catch (error) { notify('无法连接本地服务：' + error.message, true); }
  finally { desktopReady(); }
})();
