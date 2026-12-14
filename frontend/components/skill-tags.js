import {node} from '../shared/dom.js';

export function tags(skills, remove) {
  const row = node('div', 'skill-tags');
  skills.forEach((skill, i) => {
    const button = node('button', 'skill-tag');
    button.type = 'button';
    button.title = (i + 1) + '. ' + skill.id + '\n' + skill.description;
    button.append(node('span', '', (skill.source === 'auto' ? '已加载：' : '◇ ') + skill.id));
    if (remove) {
      button.append(node('span', '', '×'));
      button.setAttribute('aria-label', '移除 ' + skill.id);
      button.onclick = () => remove(skill);
    } else {
      button.onclick = () => {
        const dialog = node('dialog', 'skill-info');
        const close = node('button', 'quiet', '关闭');
        close.onclick = () => dialog.close();
        dialog.onclose = () => dialog.remove();
        dialog.append(node('strong', '', skill.id), node('p', '', skill.description),
          node('small', '', '版本 ' + skill.version.slice(0, 12) + (skill.owners?.length ? ' · ' + skill.owners.join('、') : '')), close);
        document.body.append(dialog); dialog.showModal();
      };
    }
    row.append(button);
  });
  return row;
}
