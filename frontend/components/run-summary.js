import {node} from '../shared/dom.js';

const tools = {
  list_documents: '查看课程资料', search_documents: '搜索课程资料', read_pages: '读取课程页面',
  read_file: '读取辅助资料', ls: '查看辅助资料', grep: '搜索辅助资料', glob: '查找辅助资料'
};
const stages = {generating: '正在生成回答…', tools: '正在准备工具…', verifying: '正在核对资料…', compressing: '正在压缩对话历史…'};

export function progressLabel(event) {
  const {type, data} = event;
  if (type === 'stage') return stages[data.name];
  if (type === 'tool') {
    if (data.status === 'error') return '工具未完成，正在处理…';
    return data.status === 'running' ? '正在' + (tools[data.name] || '调用 ' + data.name) + '…' : '正在整理结果…';
  }
  if (type === 'skill') return '已加载 ' + data.id;
}

const seconds = ms => ms < 100 ? ms + ' 毫秒' : (ms / 1000).toFixed(1) + ' 秒';

export function runDetails(info) {
  const details = node('details', 'run-details');
  details.append(node('summary', '', '运行详情'));
  const rows = node('dl', '');
  const add = (key, value) => rows.append(node('dt', '', key), node('dd', '', String(value)));
  add('模型', info.model);
  add('总耗时', seconds(info.duration_ms));
  add('模型调用', info.model_calls + ' 次');
  add('工具调用', info.steps.length + ' 次');
  if (info.input_limit && info.estimated_input) {
    add('上下文峰值（估算）', info.estimated_input + ' / ' + info.input_limit + ' tokens');
  }
  if (info.input_tokens != null) add('模型报告用量', '输入 ' + info.input_tokens + ' · 输出 ' + info.output_tokens + ' tokens');
  if (info.compressed) add('历史压缩', '已执行');
  if (info.trimmed) add('输入调整', '已按预算精简');
  if (info.omitted_skills) add('自动候选', '已省略 ' + info.omitted_skills + ' 项');
  if (info.evidence_count) add('课程资料', info.evidence_count + ' 个片段');
  if (info.unavailable?.length) add('不可用服务', info.unavailable.join('、'));
  for (const step of info.steps) {
    add(tools[step.name] || step.name, (step.status === 'error' ? '失败 · ' : '') + seconds(step.duration_ms));
  }
  details.append(rows);
  return details;
}
