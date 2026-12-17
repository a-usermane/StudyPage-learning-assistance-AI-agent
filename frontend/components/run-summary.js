const tools = {
  list_documents: '查看课程资料', search_documents: '搜索课程资料', read_pages: '读取课程页面',
  read_file: '读取辅助资料', ls: '查看辅助资料', grep: '搜索辅助资料', glob: '查找辅助资料'
};
const stages = {queued: '正在等待模型空位…', compatibility:'接口不支持可选参数，正在使用兼容模式…', initializing: '正在加载 AI 组件…', generating: '正在生成回答…', tools: '正在准备工具…', verifying: '正在核对资料…', compressing: '正在压缩对话历史…'};

export function progressLabel(event) {
  const {type, data} = event;
  if (type === 'stage') return stages[data.name];
  if (type === 'tool') {
    if (data.status === 'error') return '工具未完成，正在处理…';
    return data.status === 'running' ? '正在' + (tools[data.name] || '调用 ' + data.name) + '…' : '正在整理结果…';
  }
  if (type === 'skill') return '已加载 ' + data.id;
}
