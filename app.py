"""
AI IT Support Chatbot - Flask Application
=========================================
Production-ready entry point for Render deployment.
"""

from flask import Flask, render_template, request, jsonify, session
from flask_cors import CORS
from datetime import datetime
import uuid
import os
import logging
from logging.handlers import RotatingFileHandler
from dotenv import load_dotenv

load_dotenv()

from chatbot_engine import ITSupportChatbot
from database import DatabaseManager

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'change-this-in-production')
CORS(app)

app.config['JSON_SORT_KEYS'] = False
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024


def setup_logging():
    log_level = getattr(logging, os.environ.get('LOG_LEVEL', 'INFO').upper(), logging.INFO)
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')

    # Console handler — always works on Render
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(log_level)
    app.logger.addHandler(console_handler)

    # Optional file handler
    try:
        log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
        os.makedirs(log_dir, exist_ok=True)
        fh = RotatingFileHandler(os.path.join(log_dir, 'chatbot.log'), maxBytes=10485760, backupCount=5)
        fh.setFormatter(formatter)
        fh.setLevel(log_level)
        app.logger.addHandler(fh)
    except Exception:
        pass

    app.logger.setLevel(log_level)


setup_logging()

# Initialise shared components — errors here crash startup which gives a clear Render log
chatbot = ITSupportChatbot('rules.json')
db = DatabaseManager()

# ==================== HEALTH CHECK ====================

@app.route('/health')
def health_check():
    """Render uses this to verify the service is up."""
    return jsonify({'status': 'ok', 'timestamp': datetime.now().isoformat()}), 200

# ==================== WEB ROUTES ====================

@app.route('/')
def index():
    if 'session_id' not in session:
        session['session_id'] = str(uuid.uuid4())
    return render_template('index.html')

@app.route('/admin')
def admin_dashboard():
    stats = db.get_ticket_statistics()
    return jsonify({'message': 'Admin Dashboard', 'statistics': stats})

# ==================== CHAT ====================

@app.route('/api/chat', methods=['POST'])
def chat():
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No JSON data provided'}), 400

        user_message = data.get('message', '').strip()
        if not user_message:
            return jsonify({'success': False, 'error': 'Message is required'}), 400

        session_id = data.get('session_id') or session.get('session_id') or str(uuid.uuid4())
        app.logger.info(f"Chat - session={session_id} msg={user_message[:60]}")

        result = chatbot.get_response(user_message)

        db.log_chat_message(
            session_id=session_id,
            user_message=user_message,
            bot_response=result['response'],
            confidence=result.get('confidence'),
            category=result.get('category'),
            escalation_triggered=result.get('escalation_required', False)
        )

        return jsonify({
            'success': True,
            'response': result['response'],
            'confidence': result.get('confidence', 0),
            'category': result.get('category', 'Unknown'),
            'escalation_required': result.get('escalation_required', False),
            'session_id': session_id,
            'timestamp': datetime.now().isoformat()
        })

    except Exception as e:
        app.logger.error(f"Chat error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/chat/suggestions', methods=['GET'])
def get_suggestions():
    query = request.args.get('q', '').strip()
    if len(query) < 2:
        return jsonify({'suggestions': []})
    return jsonify({'suggestions': chatbot.get_suggestions(query), 'query': query})

@app.route('/api/chat/categories', methods=['GET'])
def get_categories():
    cats = chatbot.get_all_categories()
    return jsonify({'categories': cats, 'count': len(cats)})

# ==================== TICKETS ====================

@app.route('/api/tickets', methods=['POST'])
def create_ticket():
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No JSON data provided'}), 400

        for field in ['name', 'email', 'issue_description']:
            if not data.get(field):
                return jsonify({'success': False, 'error': f'{field.replace("_", " ").title()} is required'}), 400

        result = db.create_ticket(
            name=data['name'].strip(),
            email=data['email'].strip().lower(),
            issue_description=data['issue_description'].strip(),
            category=data.get('category', 'General'),
            priority=data.get('priority', 'Medium'),
            chat_session_id=data.get('session_id')
        )
        if result['success']:
            app.logger.info(f"Ticket {result['ticket_number']} created for {data['email']}")
        return jsonify(result)

    except Exception as e:
        app.logger.error(f"Ticket create error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/tickets', methods=['GET'])
def list_tickets():
    tickets = db.get_all_tickets(
        status=request.args.get('status'),
        limit=request.args.get('limit', 50, type=int),
        offset=request.args.get('offset', 0, type=int)
    )
    return jsonify({'success': True, 'count': len(tickets), 'tickets': tickets})

@app.route('/api/tickets/search', methods=['GET'])
def search_tickets():
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'success': False, 'error': 'Search query is required'}), 400
    tickets = db.search_tickets(query, request.args.get('limit', 20, type=int))
    return jsonify({'success': True, 'query': query, 'count': len(tickets), 'tickets': tickets})

@app.route('/api/tickets/<ticket_number>', methods=['GET'])
def get_ticket(ticket_number):
    ticket = db.get_ticket(ticket_number)
    if ticket:
        return jsonify({'success': True, 'ticket': ticket})
    return jsonify({'success': False, 'error': f'Ticket {ticket_number} not found'}), 404

@app.route('/api/tickets/user/<email>', methods=['GET'])
def get_user_tickets(email):
    tickets = db.get_tickets_by_email(email, request.args.get('limit', 10, type=int))
    return jsonify({'success': True, 'email': email, 'count': len(tickets), 'tickets': tickets})

@app.route('/api/tickets/<ticket_number>/status', methods=['PUT'])
def update_ticket_status(ticket_number):
    try:
        data = request.get_json()
        if not data or not data.get('status'):
            return jsonify({'success': False, 'error': 'Status is required'}), 400
        result = db.update_ticket_status(ticket_number, data['status'], data.get('resolution_notes'))
        return jsonify(result)
    except Exception as e:
        app.logger.error(f"Ticket update error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

# ==================== STATISTICS ====================

@app.route('/api/statistics', methods=['GET'])
def get_statistics():
    try:
        return jsonify({
            'success': True,
            'statistics': {
                'tickets': db.get_ticket_statistics(),
                'timestamp': datetime.now().isoformat()
            }
        })
    except Exception as e:
        app.logger.error(f"Stats error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

# ==================== SESSIONS ====================

@app.route('/api/sessions', methods=['POST'])
def start_session():
    try:
        data = request.get_json() or {}
        session_id = str(uuid.uuid4())
        db.start_chat_session(session_id, data.get('user_name'), data.get('user_email'))
        session['session_id'] = session_id
        return jsonify({'success': True, 'session_id': session_id})
    except Exception as e:
        app.logger.error(f"Session start error: {e}", exc_info=True)
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/sessions/<session_id>/end', methods=['POST'])
def end_session(session_id):
    try:
        data = request.get_json() or {}
        result = db.end_chat_session(session_id, data.get('issue_resolved', False))
        return jsonify({'success': result})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/sessions/<session_id>/history', methods=['GET'])
def get_session_history(session_id):
    try:
        history = db.get_chat_history(session_id)
        return jsonify({'success': True, 'session_id': session_id, 'count': len(history), 'history': history})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# ==================== DIALOGFLOW ====================

@app.route('/api/dialogflow/webhook', methods=['POST'])
def dialogflow_webhook():
    try:
        req = request.get_json()
        query_text = req.get('queryResult', {}).get('queryText', '')
        result = chatbot.get_response(query_text)
        return jsonify({
            'fulfillmentText': result['response'],
            'fulfillmentMessages': [{'text': {'text': [result['response']]}}],
            'payload': {
                'confidence': result.get('confidence'),
                'category': result.get('category'),
                'escalation_required': result.get('escalation_required', False)
            }
        })
    except Exception as e:
        app.logger.error(f"Dialogflow webhook error: {e}", exc_info=True)
        return jsonify({'fulfillmentText': 'Sorry, I encountered an error.'})

# ==================== ERROR HANDLERS ====================

@app.errorhandler(404)
def not_found(e):
    return jsonify({'success': False, 'error': 'Endpoint not found'}), 404

@app.errorhandler(405)
def method_not_allowed(e):
    return jsonify({'success': False, 'error': 'Method not allowed'}), 405

@app.errorhandler(500)
def internal_error(e):
    app.logger.error(f"Unhandled error: {e}", exc_info=True)
    return jsonify({'success': False, 'error': str(e)}), 500

# ==================== MAIN ====================

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_ENV', 'production') == 'development'
    app.run(host='0.0.0.0', port=port, debug=debug, threaded=True)
