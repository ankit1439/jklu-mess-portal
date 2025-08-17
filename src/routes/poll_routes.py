from flask import Blueprint, jsonify, request
from functools import wraps
from src.models.mess_models import (
    db, Poll, PollOption, PollVote, AdminUser,
    create_user_identifier
)
from datetime import datetime
import hashlib

poll_bp = Blueprint('poll', __name__)

def get_client_ip():
    """Get client IP address from request"""
    if request.environ.get('HTTP_X_FORWARDED_FOR') is None:
        return request.environ['REMOTE_ADDR']
    else:
        return request.environ['HTTP_X_FORWARDED_FOR']

def get_user_agent():
    """Get user agent from request"""
    return request.headers.get('User-Agent', '')

def create_session_id():
    """Create a unique session ID"""
    timestamp = str(datetime.utcnow().timestamp())
    ip = get_client_ip()
    user_agent = get_user_agent()
    session_data = f"{timestamp}:{ip}:{user_agent}"
    return hashlib.md5(session_data.encode()).hexdigest()

def require_admin_auth(f):
    """Decorator to require admin authentication"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        from src.routes.admin_routes import verify_jwt_token
        
        # Get token from Authorization header
        auth_header = request.headers.get('Authorization')
        if not auth_header or not auth_header.startswith('Bearer '):
            return jsonify({
                'success': False,
                'error': {
                    'code': 'UNAUTHORIZED',
                    'message': 'Missing or invalid authorization header'
                }
            }), 401
        
        token = auth_header.split(' ')[1]
        
        # Verify JWT token
        admin_id = verify_jwt_token(token)
        if not admin_id:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'INVALID_TOKEN',
                    'message': 'Invalid or expired token'
                }
            }), 401
        
        # Check if admin exists and is active
        admin = AdminUser.query.get(admin_id)
        if not admin or not admin.is_active:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'ADMIN_NOT_FOUND',
                    'message': 'Admin user not found or inactive'
                }
            }), 401
        
        # Add admin to request context
        request.current_admin = admin
        
        return f(*args, **kwargs)
    return decorated_function

# Public endpoints for viewing and voting on polls

@poll_bp.route('/polls', methods=['GET'])
def get_active_polls():
    """Get all active polls"""
    try:
        polls = Poll.query.filter_by(is_active=True).order_by(Poll.created_at.desc()).all()
        
        # Filter out expired polls
        active_polls = []
        for poll in polls:
            if not poll.is_expired():
                active_polls.append(poll.to_dict())
        
        return jsonify({
            'success': True,
            'data': active_polls
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while fetching polls'
            }
        }), 500

@poll_bp.route('/polls/<int:poll_id>', methods=['GET'])
def get_poll(poll_id):
    """Get a specific poll with its options"""
    try:
        poll = Poll.query.get(poll_id)
        
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        if not poll.is_active or poll.is_expired():
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_INACTIVE',
                    'message': 'Poll is not active or has expired'
                }
            }), 400
        
        return jsonify({
            'success': True,
            'data': poll.to_dict()
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while fetching poll'
            }
        }), 500

@poll_bp.route('/polls/<int:poll_id>/vote', methods=['POST'])
def vote_on_poll(poll_id):
    """Vote on a poll"""
    try:
        data = request.json
        
        # Validate required fields
        if not data or 'option_id' not in data:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'MISSING_OPTION',
                    'message': 'Option ID is required'
                }
            }), 400
        
        # Get poll
        poll = Poll.query.get(poll_id)
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        if not poll.is_active or poll.is_expired():
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_INACTIVE',
                    'message': 'Poll is not active or has expired'
                }
            }), 400
        
        # Get poll option
        option = PollOption.query.get(data['option_id'])
        if not option or option.poll_id != poll_id:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'INVALID_OPTION',
                    'message': 'Invalid poll option'
                }
            }), 400
        
        # Get client information
        ip_address = get_client_ip()
        user_agent = get_user_agent()
        user_identifier = create_user_identifier(ip_address, user_agent)
        session_id = create_session_id()
        
        # Create poll vote key for cookie
        poll_vote_key = f"poll_vote_{poll_id}"
        
        # Check if user has already voted (unless multiple votes are allowed)
        if not poll.allow_multiple_votes:
            # Check cookie first
            cookie_value = request.cookies.get(poll_vote_key)
            if cookie_value:
                return jsonify({
                    'success': False,
                    'error': {
                        'code': 'DUPLICATE_VOTE',
                        'message': 'You have already voted on this poll'
                    }
                }), 400
            
            # Fallback to database check
            existing_vote = PollVote.query.filter_by(
                poll_id=poll_id,
                user_identifier=user_identifier
            ).first()
            
            if existing_vote:
                return jsonify({
                    'success': False,
                    'error': {
                        'code': 'DUPLICATE_VOTE',
                        'message': 'You have already voted on this poll'
                    }
                }), 400
        
        # Create new vote
        vote = PollVote(
            poll_id=poll_id,
            option_id=data['option_id'],
            user_identifier=user_identifier,
            ip_address=ip_address,
            session_id=session_id
        )
        
        db.session.add(vote)
        db.session.commit()
        
        # Create response with cookie
        response = jsonify({
            'success': True,
            'message': 'Vote submitted successfully',
            'vote_id': vote.id
        })
        
        # Set cookie to prevent duplicate voting (unless multiple votes allowed)
        if not poll.allow_multiple_votes:
            from datetime import datetime, timedelta
            expires = poll.expires_at if poll.expires_at else datetime.utcnow() + timedelta(days=30)
            response.set_cookie(
                poll_vote_key, 
                value=str(vote.id),
                expires=expires,
                httponly=True,
                secure=False,  # Set to True in production with HTTPS
                samesite='Lax'
            )
        
        return response, 201
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while submitting your vote'
            }
        }), 500

@poll_bp.route('/polls/<int:poll_id>/check-vote', methods=['POST'])
def check_poll_vote_status(poll_id):
    """Check if user has already voted on a poll"""
    try:
        # Get poll
        poll = Poll.query.get(poll_id)
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        # Create poll vote key for cookie
        poll_vote_key = f"poll_vote_{poll_id}"
        
        # Check cookie first
        cookie_value = request.cookies.get(poll_vote_key)
        if cookie_value:
            return jsonify({
                'success': True,
                'has_voted': True,
                'can_vote_again': poll.allow_multiple_votes,
                'vote_details': {'vote_id': cookie_value, 'source': 'cookie'}
            }), 200
        
        # Fallback to database check
        ip_address = get_client_ip()
        user_agent = get_user_agent()
        user_identifier = create_user_identifier(ip_address, user_agent)
        
        # Check if user has already voted
        existing_vote = PollVote.query.filter_by(
            poll_id=poll_id,
            user_identifier=user_identifier
        ).first()
        
        return jsonify({
            'success': True,
            'has_voted': existing_vote is not None,
            'can_vote_again': poll.allow_multiple_votes,
            'vote_details': existing_vote.to_dict() if existing_vote else None
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while checking vote status'
            }
        }), 500

# Admin endpoints for managing polls

@poll_bp.route('/admin/polls', methods=['GET'])
@require_admin_auth
def get_all_polls():
    """Get all polls (admin only)"""
    try:
        # Get query parameters
        page = request.args.get('page', 1, type=int)
        limit = request.args.get('limit', 50, type=int)
        is_active = request.args.get('is_active')
        
        # Build query
        query = Poll.query
        
        # Apply filters
        if is_active is not None:
            query = query.filter(Poll.is_active == (is_active.lower() == 'true'))
        
        # Order by creation date (newest first)
        query = query.order_by(Poll.created_at.desc())
        
        # Get total count
        total = query.count()
        
        # Apply pagination
        polls = query.paginate(
            page=page, 
            per_page=limit, 
            error_out=False
        ).items
        
        # Calculate pagination info
        total_pages = (total + limit - 1) // limit
        
        return jsonify({
            'success': True,
            'data': [poll.to_dict() for poll in polls],
            'pagination': {
                'page': page,
                'limit': limit,
                'total': total,
                'pages': total_pages,
                'has_next': page < total_pages,
                'has_prev': page > 1
            }
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while fetching polls'
            }
        }), 500

@poll_bp.route('/admin/polls', methods=['POST'])
@require_admin_auth
def create_poll():
    """Create a new poll (admin only)"""
    try:
        data = request.json
        
        # Validate required fields
        required_fields = ['title', 'options']
        for field in required_fields:
            if field not in data or not data[field]:
                return jsonify({
                    'success': False,
                    'error': {
                        'code': 'MISSING_FIELD',
                        'message': f'Missing required field: {field}'
                    }
                }), 400
        
        # Validate options
        if not isinstance(data['options'], list) or len(data['options']) < 2:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'INVALID_OPTIONS',
                    'message': 'At least 2 options are required'
                }
            }), 400
        
        # Parse expires_at if provided
        expires_at = None
        if data.get('expires_at'):
            try:
                expires_at = datetime.fromisoformat(data['expires_at'].replace('Z', '+00:00'))
            except ValueError:
                return jsonify({
                    'success': False,
                    'error': {
                        'code': 'INVALID_DATE',
                        'message': 'Invalid expires_at format. Use ISO format.'
                    }
                }), 400
        
        # Create poll
        poll = Poll(
            title=data['title'],
            description=data.get('description', ''),
            created_by=request.current_admin.id,
            expires_at=expires_at,
            allow_multiple_votes=data.get('allow_multiple_votes', False)
        )
        
        db.session.add(poll)
        db.session.flush()  # Get poll ID
        
        # Create poll options
        for i, option_text in enumerate(data['options']):
            option = PollOption(
                poll_id=poll.id,
                option_text=option_text,
                option_order=i
            )
            db.session.add(option)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Poll created successfully',
            'data': poll.to_dict()
        }), 201
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while creating poll'
            }
        }), 500

@poll_bp.route('/admin/polls/<int:poll_id>', methods=['PUT'])
@require_admin_auth
def update_poll(poll_id):
    """Update a poll (admin only)"""
    try:
        data = request.json
        
        # Get poll
        poll = Poll.query.get(poll_id)
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        # Update poll fields
        if 'title' in data:
            poll.title = data['title']
        if 'description' in data:
            poll.description = data['description']
        if 'is_active' in data:
            poll.is_active = data['is_active']
        if 'allow_multiple_votes' in data:
            poll.allow_multiple_votes = data['allow_multiple_votes']
        
        # Update expires_at if provided
        if 'expires_at' in data:
            if data['expires_at']:
                try:
                    poll.expires_at = datetime.fromisoformat(data['expires_at'].replace('Z', '+00:00'))
                except ValueError:
                    return jsonify({
                        'success': False,
                        'error': {
                            'code': 'INVALID_DATE',
                            'message': 'Invalid expires_at format. Use ISO format.'
                        }
                    }), 400
            else:
                poll.expires_at = None
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Poll updated successfully',
            'data': poll.to_dict()
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while updating poll'
            }
        }), 500

@poll_bp.route('/admin/polls/<int:poll_id>', methods=['DELETE'])
@require_admin_auth
def delete_poll(poll_id):
    """Delete a poll (admin only)"""
    try:
        # Get poll
        poll = Poll.query.get(poll_id)
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        db.session.delete(poll)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Poll deleted successfully'
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while deleting poll'
            }
        }), 500

@poll_bp.route('/admin/polls/<int:poll_id>/results', methods=['GET'])
@require_admin_auth
def get_poll_results(poll_id):
    """Get detailed poll results (admin only)"""
    try:
        # Get poll
        poll = Poll.query.get(poll_id)
        if not poll:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'POLL_NOT_FOUND',
                    'message': 'Poll not found'
                }
            }), 404
        
        # Get detailed results
        results = {
            'poll': poll.to_dict(),
            'total_votes': poll.get_total_votes(),
            'options_results': []
        }
        
        for option in poll.options:
            option_result = option.to_dict()
            option_result['percentage'] = (option.get_vote_count() / max(poll.get_total_votes(), 1)) * 100
            results['options_results'].append(option_result)
        
        return jsonify({
            'success': True,
            'data': results
        }), 200
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'INTERNAL_ERROR',
                'message': 'An error occurred while fetching poll results'
            }
        }), 500

# Error handlers
@poll_bp.errorhandler(404)
def not_found(error):
    return jsonify({
        'success': False,
        'error': {
            'code': 'NOT_FOUND',
            'message': 'Endpoint not found'
        }
    }), 404

@poll_bp.errorhandler(405)
def method_not_allowed(error):
    return jsonify({
        'success': False,
        'error': {
            'code': 'METHOD_NOT_ALLOWED',
            'message': 'Method not allowed for this endpoint'
        }
    }), 405

@poll_bp.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return jsonify({
        'success': False,
        'error': {
            'code': 'INTERNAL_ERROR',
            'message': 'Internal server error'
        }
    }), 500

