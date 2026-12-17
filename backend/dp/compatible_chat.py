"""Chat Completions variants: preserve provider fields only during a tool turn."""
from langchain_openai import ChatOpenAI


class CompatibleChat(ChatOpenAI):
    def _get_request_payload(self, input_, **kwargs):
        payload = super()._get_request_payload(input_,**kwargs)
        if 'max_completion_tokens' in payload:
            payload['max_tokens'] = payload.pop('max_completion_tokens')
        messages = self._convert_input(input_).to_messages()
        for msg, row in zip(messages,payload.get('messages',[])):
            if row.get('tool_calls') and msg.additional_kwargs.get('reasoning_content'):
                row['reasoning_content'] = msg.additional_kwargs['reasoning_content']
        return payload

    def _convert_chunk_to_generation_chunk(self,chunk,*args,**kwargs):
        result = super()._convert_chunk_to_generation_chunk(chunk,*args,**kwargs)
        if result:
            raw = (chunk.get('choices') or [{}])[0].get('delta') or {}
            if raw.get('reasoning_content'):
                result.message.additional_kwargs['reasoning_content'] = raw['reasoning_content']
            usage = chunk.get('usage') or {}
            if isinstance(usage,dict) and usage.get('cost') is not None:
                result.message.response_metadata.update(cost=usage['cost'],currency=usage.get('currency'))
        return result

    def _create_chat_result(self,response,*args,**kwargs):
        result = super()._create_chat_result(response,*args,**kwargs)
        data = response if isinstance(response,dict) else response.model_dump()
        for raw, gen in zip(data.get('choices',[]),result.generations):
            reasoning = raw.get('message',{}).get('reasoning_content')
            if reasoning and gen.message.tool_calls:
                gen.message.additional_kwargs['reasoning_content'] = reasoning
        return result
