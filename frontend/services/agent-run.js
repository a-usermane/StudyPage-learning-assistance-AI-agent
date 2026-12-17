import {runAgent} from './client.js';
import {operationPayload} from './text-sources.js';

// Each surface owns one controller. Replacing a run invalidates all its UI callbacks.
export class AgentRunController {
  constructor(transport = runAgent) {
    this.transport = transport;
    this.current = null;
  }
  get busy() { return Boolean(this.current); }
  start(courseId, source, options, onEvent = () => {}) {
    this.reset();
    const payload = {...operationPayload(source), ...options};
    const controller = new AbortController();
    const run = {
      owns: () => this.current === run,
      accepts: () => run.owns() && !controller.signal.aborted,
      abort: reason => controller.abort(reason)
    };
    this.current = run;
    run.result = Promise.resolve().then(() => {
      controller.signal.throwIfAborted();
      return this.transport(courseId, payload, {
        signal: controller.signal,
        onEvent: event => { if (run.accepts()) onEvent(event); }
      });
    }).then(result => {
      controller.signal.throwIfAborted();
      return result;
    }, error => {
      controller.signal.throwIfAborted();
      throw error;
    });
    return run;
  }
  finish(run) {
    if (!run.owns()) return false;
    this.current = null;
    return true;
  }
  stop() { this.current?.abort(); }
  reset(reason) {
    const run = this.current;
    this.current = null;
    run?.abort(reason);
  }
}
