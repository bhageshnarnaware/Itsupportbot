"""
Database Module for IT Support Chatbot
======================================
Handles SQLite database operations for support tickets and chat history.
"""

import sqlite3
import json
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import os


class DatabaseManager:
    """
    Database Manager for IT Support Ticket System
    """

    def __init__(self, db_path: str = None):
        """
        Initialize database manager.
        db_path is resolved in priority order:
          1. Explicit argument
          2. DATABASE_PATH environment variable
          3. Default: <script_dir>/database/tickets.db
        """
        script_dir = os.path.dirname(os.path.abspath(__file__))

        if db_path:
            resolved = db_path
        else:
            env_path = os.environ.get('DATABASE_PATH', '')
            if env_path:
                resolved = env_path
            else:
                resolved = os.path.join(script_dir, 'database', 'tickets.db')

        # If the path is relative, anchor it to script_dir
        if not os.path.isabs(resolved):
            resolved = os.path.join(script_dir, resolved)

        self.db_path = resolved

        # Ensure the directory exists
        db_dir = os.path.dirname(self.db_path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

        self.init_database()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_database(self) -> None:
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS support_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_number TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                issue_description TEXT NOT NULL,
                category TEXT DEFAULT 'General',
                priority TEXT DEFAULT 'Medium',
                status TEXT DEFAULT 'Open',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                resolved_at TIMESTAMP,
                assigned_to TEXT,
                resolution_notes TEXT,
                chat_session_id TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                user_message TEXT NOT NULL,
                bot_response TEXT NOT NULL,
                confidence REAL,
                category TEXT,
                escalation_triggered BOOLEAN DEFAULT 0
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chat_sessions (
                session_id TEXT PRIMARY KEY,
                user_name TEXT,
                user_email TEXT,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                ended_at TIMESTAMP,
                issue_resolved BOOLEAN DEFAULT 0,
                ticket_created BOOLEAN DEFAULT 0,
                ticket_id INTEGER,
                FOREIGN KEY (ticket_id) REFERENCES support_tickets(id)
            )
        ''')

        cursor.execute('CREATE INDEX IF NOT EXISTS idx_tickets_status ON support_tickets(status)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_tickets_email ON support_tickets(email)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chat_session ON chat_history(session_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_chat_timestamp ON chat_history(timestamp)')

        conn.commit()
        conn.close()
        print(f"✓ Database initialized at: {self.db_path}")

    # ==================== TICKET METHODS ====================

    def create_ticket(self, name, email, issue_description,
                      category="General", priority="Medium", chat_session_id=None) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        ticket_number = self._generate_ticket_number()
        try:
            cursor.execute('''
                INSERT INTO support_tickets
                (ticket_number, name, email, issue_description, category, priority, chat_session_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (ticket_number, name, email, issue_description, category, priority, chat_session_id))
            ticket_id = cursor.lastrowid

            if chat_session_id:
                cursor.execute('''
                    UPDATE chat_sessions SET ticket_created = 1, ticket_id = ?
                    WHERE session_id = ?
                ''', (ticket_id, chat_session_id))

            conn.commit()
            return {
                'success': True,
                'ticket_id': ticket_id,
                'ticket_number': ticket_number,
                'message': f'Support ticket {ticket_number} created successfully!'
            }
        except sqlite3.IntegrityError:
            return {'success': False, 'error': 'Failed to generate unique ticket number. Please try again.'}
        finally:
            conn.close()

    def get_ticket(self, ticket_number: str) -> Optional[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM support_tickets WHERE ticket_number = ?', (ticket_number,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    def get_tickets_by_email(self, email: str, limit: int = 10) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM support_tickets WHERE email = ?
            ORDER BY created_at DESC LIMIT ?
        ''', (email, limit))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def update_ticket_status(self, ticket_number, status, resolution_notes=None) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()
        update_fields = ['status = ?', 'updated_at = CURRENT_TIMESTAMP']
        params = [status]

        if status.lower() in ['resolved', 'closed']:
            update_fields.append('resolved_at = CURRENT_TIMESTAMP')
        if resolution_notes:
            update_fields.append('resolution_notes = ?')
            params.append(resolution_notes)

        params.append(ticket_number)
        cursor.execute(f'''
            UPDATE support_tickets SET {', '.join(update_fields)}
            WHERE ticket_number = ?
        ''', params)

        success = cursor.rowcount > 0
        conn.commit()
        conn.close()
        if success:
            return {'success': True, 'message': f'Ticket {ticket_number} updated to {status}'}
        return {'success': False, 'error': f'Ticket {ticket_number} not found'}

    def get_all_tickets(self, status=None, limit=50, offset=0) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        if status:
            cursor.execute('''
                SELECT * FROM support_tickets WHERE status = ?
                ORDER BY created_at DESC LIMIT ? OFFSET ?
            ''', (status, limit, offset))
        else:
            cursor.execute('''
                SELECT * FROM support_tickets
                ORDER BY created_at DESC LIMIT ? OFFSET ?
            ''', (limit, offset))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_ticket_statistics(self) -> Dict:
        conn = self.get_connection()
        cursor = conn.cursor()

        cursor.execute('SELECT COUNT(*) as total FROM support_tickets')
        total = cursor.fetchone()['total']

        cursor.execute('SELECT status, COUNT(*) as count FROM support_tickets GROUP BY status')
        by_status = {r['status']: r['count'] for r in cursor.fetchall()}

        cursor.execute('SELECT priority, COUNT(*) as count FROM support_tickets GROUP BY priority')
        by_priority = {r['priority']: r['count'] for r in cursor.fetchall()}

        cursor.execute('''
            SELECT COUNT(*) as count FROM support_tickets
            WHERE DATE(created_at) = DATE('now')
        ''')
        today = cursor.fetchone()['count']

        cursor.execute('''
            SELECT AVG((julianday(resolved_at) - julianday(created_at)) * 24) as avg_hours
            FROM support_tickets WHERE resolved_at IS NOT NULL
        ''')
        result = cursor.fetchone()
        avg_hours = round(result['avg_hours'], 2) if result['avg_hours'] else 0

        conn.close()
        return {
            'total_tickets': total,
            'by_status': by_status,
            'by_priority': by_priority,
            'today_tickets': today,
            'avg_resolution_hours': avg_hours
        }

    # ==================== CHAT METHODS ====================

    def start_chat_session(self, session_id, user_name=None, user_email=None) -> bool:
        conn = self.get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute('''
                INSERT OR IGNORE INTO chat_sessions (session_id, user_name, user_email)
                VALUES (?, ?, ?)
            ''', (session_id, user_name, user_email))
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            conn.close()

    def end_chat_session(self, session_id, issue_resolved=False) -> bool:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE chat_sessions SET ended_at = CURRENT_TIMESTAMP, issue_resolved = ?
            WHERE session_id = ?
        ''', (issue_resolved, session_id))
        conn.commit()
        success = cursor.rowcount > 0
        conn.close()
        return success

    def log_chat_message(self, session_id, user_message, bot_response,
                         confidence=None, category=None, escalation_triggered=False) -> bool:
        conn = self.get_connection()
        cursor = conn.cursor()
        # Ensure the session row exists (INSERT OR IGNORE) so FK is satisfied
        cursor.execute('''
            INSERT OR IGNORE INTO chat_sessions (session_id) VALUES (?)
        ''', (session_id,))
        cursor.execute('''
            INSERT INTO chat_history
            (session_id, user_message, bot_response, confidence, category, escalation_triggered)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (session_id, user_message, bot_response, confidence, category, int(escalation_triggered)))
        conn.commit()
        conn.close()
        return True

    def get_chat_history(self, session_id) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT * FROM chat_history WHERE session_id = ? ORDER BY timestamp ASC
        ''', (session_id,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def get_recent_chats(self, limit=50) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM chat_sessions ORDER BY started_at DESC LIMIT ?', (limit,))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def search_tickets(self, query, limit=20) -> List[Dict]:
        conn = self.get_connection()
        cursor = conn.cursor()
        pattern = f"%{query}%"
        cursor.execute('''
            SELECT * FROM support_tickets
            WHERE ticket_number LIKE ? OR name LIKE ? OR email LIKE ?
               OR issue_description LIKE ? OR category LIKE ?
            ORDER BY created_at DESC LIMIT ?
        ''', (pattern, pattern, pattern, pattern, pattern, limit))
        rows = cursor.fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def _generate_ticket_number(self) -> str:
        date_str = datetime.now().strftime('%Y%m%d')
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute('''
            SELECT COUNT(*) as count FROM support_tickets
            WHERE DATE(created_at) = DATE('now')
        ''')
        count = cursor.fetchone()['count'] + 1
        conn.close()
        return f"IT-{date_str}-{count:04d}"

    def close(self):
        pass


if __name__ == "__main__":
    db = DatabaseManager()
    print("✓ Database module OK")
