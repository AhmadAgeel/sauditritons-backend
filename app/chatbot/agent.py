import json
import time
from pathlib import Path
from typing import Literal

import faiss
import numpy as np
import requests
from openai import OpenAI

from app.config import settings
from app.chatbot.schemas import AgentResponse

DATA_DIR = Path(__file__).resolve().parent
SESSION_TIMEOUT = 20 * 60
TEMPERATURE = 0.4
HISTORY_LIMIT = 8
TOP_K = 8


class ChatAgent:
    def __init__(self):
        self.client = OpenAI(api_key=settings.openai_api_key)

        # Load knowledge
        self.passages = []
        for path in (DATA_DIR / 'storage').glob('*.json'):
            with open(path, 'r', encoding='utf-8') as f:
                self.passages.extend(json.load(f))

        # Load prompt
        with open(DATA_DIR / 'prompt.md', 'r', encoding='utf-8') as f:
            self.system_prompt = f.read().strip()

        # Build FAISS
        texts = [p['text'] for p in self.passages]
        embs = self.client.embeddings.create(model=settings.model_embed, input=texts).data
        vecs = np.array([np.array(e.embedding, dtype='float32') for e in embs])
        faiss.normalize_L2(vecs)

        self.dim = vecs.shape[1]
        self.index = faiss.IndexFlatIP(self.dim)
        self.index.add(vecs)

        # Session store
        self.sessions = {}

    @staticmethod
    def clean_messages(messages):
        return [{
            "role": m["role"],
            "content": m["content"]
        } for m in messages]
    
    def get_history(self, session_id, page_instance_id=None):
        return self.sessions[session_id]['history']

    def _cleanup_sessions(self, now: float):
        expired = [
            s for s, data in self.sessions.items()
            if now - data['last_seen'] > SESSION_TIMEOUT
        ]
        for s in expired:
            del self.sessions[s]

    def chat(self, message: str, session_id: str, page_instance_id: str, recursive_call: bool = False):
        now = time.time()
        self._cleanup_sessions(now)

        if session_id not in self.sessions:
            self.sessions[session_id] = {'history': [], 'last_seen': now}
        history = self.get_history(session_id)

        # Retrieve
        q_emb = self.client.embeddings.create(model=settings.model_embed, input=[message]).data[0].embedding
        q_emb = np.array(q_emb, dtype='float32')
        faiss.normalize_L2(q_emb.reshape(1, -1))

        D, I = self.index.search(q_emb.reshape(1, -1), min(TOP_K, len(self.passages)))
        hits = [self.passages[i] for i in I[0]]
        context = '\n\n'.join([h['text'] for h in hits])

        prompt = f'{self.system_prompt}\n\nContext:\n{context}'

        messages = [{
            'role': 'system',
            'content': prompt
        }] + history[-HISTORY_LIMIT:]

        user_msg = message.strip()
        short_replies = ('yes', 'no', 'sure', 'please', 'ok')
        if history and user_msg.lower() in short_replies:
            messages.append({
                'role': 'developer',
                'content': f"The user replied '{user_msg}' to your last offer. Continue naturally without restarting or greeting again."
            })
        messages.append({'role': 'user', 'content': user_msg})

        resp = self.client.responses.parse(
            model=settings.model_chat,
            input=self.clean_messages(messages),
            text_format=AgentResponse,
            temperature=TEMPERATURE
        )
        out = resp.output_parsed.model_dump()

        # Save history
        history.extend([
            {'role': 'user', 'content': message, 'page_instance_id': page_instance_id},
            {'role': 'assistant', 'content': out['answer'], 'page_instance_id': page_instance_id}
        ])
        self.sessions[session_id]['last_seen'] = now

        out['sources'] = [{
            'section': h['section'],
            'score': round(float(s), 3)
        } for h, s in zip(hits, D[0])]

        return out

    def get_chat(self, session_id: str, page_instance_id: str):
        history = self.get_history(session_id)
        role_map = {
            'user': 'User',
            'assistant': 'Saqr'
        }
        lines = [
            f'## {role_map[message["role"]]}:\n{message["content"].strip()}'
            for message in history
            if message.get('page_instance_id') == page_instance_id
            and message['role'] in ('user', 'assistant')
        ]
        return '\n\n\n'.join(lines)

    def handle_decision(
        self,
        decision: Literal['confirmed', 'refused', 'cancelled'],
        session_id: str,
        page_instance_id: str,
        name: str | None = None,
        email: str | None = None,
    ):
        msg = {'role': 'developer', 'page_instance_id': page_instance_id}
        # --- build developer event message ---
        if decision == 'confirmed':
            name = name.strip().title()
            email = email.strip().lower()
            chat = self.get_chat(session_id, page_instance_id)

            # ✅ second API call: send to Make (escalation)
            self.escalate(name, email, chat)

            msg['content'] = f'''
                UI_EVENT: The user confirmed they want a follow-up.
                Name={name}
                Email={email}
                A confirmation email with the chat will be sent to the user right away right away.
                Next: acknowledge confirmation briefly and say the team will follow up.
            '''
        elif decision == 'refused':
            msg['content'] = 'UI_EVENT: The user refused the follow-up offer. Respond briefly and continue normally.'
        else:  # cancelled
            msg['content'] = 'UI_EVENT: The user cancelled providing contact info. Respond briefly and continue normally.'

        history = self.get_history(session_id)
        self.sessions[session_id]['last_seen'] = time.time()
        messages = [{
            'role': 'system',
            'content': self.system_prompt
        }] + history[-HISTORY_LIMIT:] + [msg]

        resp = self.client.responses.parse(
            model=settings.model_chat,
            input=self.clean_messages(messages),
            text_format=AgentResponse,
            temperature=TEMPERATURE
        )
        out = resp.output_parsed.model_dump()
        history.extend([
            msg,
            {'role': 'assistant', 'content': out['answer'], 'page_instance_id': page_instance_id}
        ])
        out['sources'] = []
        return out


    def escalate(self, name, email, chat):
        payload = {
            'name': name,
            'email': email,
            'chat': chat
        }

        headers = {
            'Content-Type': 'application/json',
            'x-make-apikey': settings.make_api_key
        }

        r = requests.post(settings.make_webhook_url, json=payload, headers=headers, timeout=8)
        r.raise_for_status()
