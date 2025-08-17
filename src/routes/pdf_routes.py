from flask import Blueprint, jsonify, request, send_file
from functools import wraps
from src.models.mess_models import db, MenuPDF, Complaint
from datetime import datetime
import os
import json
import secrets

pdf_bp = Blueprint('pdf', __name__)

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
        from src.models.mess_models import AdminUser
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

@pdf_bp.route('/upload-pdf', methods=['POST'])
@require_admin_auth
def upload_menu_pdf():
    """Upload menu PDF file"""
    try:
        if 'pdf_file' not in request.files:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'NO_FILE',
                    'message': 'No file provided'
                }
            }), 400
        
        file = request.files['pdf_file']
        
        if file.filename == '':
            return jsonify({
                'success': False,
                'error': {
                    'code': 'NO_FILE',
                    'message': 'No file selected'
                }
            }), 400
        
        if not file.filename.lower().endswith('.pdf'):
            return jsonify({
                'success': False,
                'error': {
                    'code': 'INVALID_FILE',
                    'message': 'Only PDF files are allowed'
                }
            }), 400
        
        # Check file size (limit to 10MB)
        file.seek(0, 2)  # Seek to end of file
        file_size = file.tell()
        file.seek(0)  # Reset to beginning
        
        if file_size > 10 * 1024 * 1024:  # 10MB limit
            return jsonify({
                'success': False,
                'error': {
                    'code': 'FILE_TOO_LARGE',
                    'message': 'File size must be less than 10MB'
                }
            }), 400
        
        # Create uploads directory if it doesn't exist
        upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'uploads')
        os.makedirs(upload_dir, exist_ok=True)
        
        # Generate unique filename
        timestamp = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
        filename = f'menu_pdf_{timestamp}.pdf'
        filepath = os.path.join(upload_dir, filename)
        
        # Save file
        file.save(filepath)
        
        # Verify file was saved correctly
        if not os.path.exists(filepath):
            return jsonify({
                'success': False,
                'error': {
                    'code': 'SAVE_ERROR',
                    'message': 'Failed to save file to server'
                }
            }), 500
        
        # Store in database
        admin_id = request.current_admin.id if hasattr(request, 'current_admin') else 1
        menu_pdf = MenuPDF(
            filename=filename,
            original_filename=file.filename,
            file_size=os.path.getsize(filepath),
            uploaded_by=admin_id
        )
        
        db.session.add(menu_pdf)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'PDF uploaded successfully',
            'data': {
                'filename': filename,
                'original_filename': file.filename,
                'file_size': menu_pdf.file_size,
                'upload_date': menu_pdf.upload_date.isoformat()
            }
        }), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({
            'success': False,
            'error': {
                'code': 'UPLOAD_ERROR',
                'message': f'An error occurred while uploading PDF: {str(e)}'
            }
        }), 500

@pdf_bp.route('/current-pdf', methods=['GET'])
@require_admin_auth
def get_current_pdf():
    """Get current menu PDF information"""
    try:
        current_pdf = MenuPDF.query.order_by(MenuPDF.upload_date.desc()).first()
        
        if current_pdf:
            return jsonify({
                'success': True,
                'data': current_pdf.to_dict()
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'NO_PDF',
                    'message': 'No PDF uploaded yet'
                }
            }), 404
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'FETCH_ERROR',
                'message': f'An error occurred while fetching PDF info: {str(e)}'
            }
        }), 500

@pdf_bp.route('/public/current-menu-pdf', methods=['GET'])
def get_public_current_pdf():
    """Get current menu PDF information (public access)"""
    try:
        current_pdf = MenuPDF.query.order_by(MenuPDF.upload_date.desc()).first()
        
        if current_pdf:
            return jsonify({
                'success': True,
                'data': current_pdf.to_dict()
            }), 200
        else:
            return jsonify({
                'success': False,
                'error': {
                    'code': 'NO_PDF',
                    'message': 'No PDF uploaded yet'
                }
            }), 404
            
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'FETCH_ERROR',
                'message': f'An error occurred while fetching PDF info: {str(e)}'
            }
        }), 500

@pdf_bp.route('/uploads/<filename>')
def serve_pdf(filename):
    """Serve uploaded PDF files"""
    try:
        upload_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'uploads')
        return send_file(os.path.join(upload_dir, filename))
    except Exception as e:
        return jsonify({
            'success': False,
            'error': {
                'code': 'FILE_NOT_FOUND',
                'message': 'File not found'
            }
        }), 404
