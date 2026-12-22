import copy
import logging
import logging.config
import pytest
from django.utils.log import RequireDebugFalse
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response
from api.exceptions import custom_exception_handler, _extract_message
from common.exceptions import ValidationError as AppValidationError, ConflictError, NotFoundError
from erp_crm_bulonera.settings import base as base_settings


class DummyView:
    pass


@pytest.mark.django_db
class TestCustomExceptionHandler:
    """Tests para custom_exception_handler de la API."""

    def test_drf_validation_error_formatting(self):
        """Validar transformacion de DRF ValidationError a sobre estandar."""
        exc = DRFValidationError({'email': ['Formato inválido']})
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 400
        assert response.data['success'] is False
        assert response.data['error']['code'] == 'VALIDATION_ERROR'
        assert response.data['error']['message'] == 'email: Formato inválido'
        assert 'trace_id' in response.data['error']

    def test_multi_field_validation_error_message(self):
        """Validar resumen en mensaje cuando hay multiples campos con error."""
        exc = DRFValidationError({
            'email': ['Formato inválido'],
            'phone': ['Campo requerido'],
        })
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 400
        assert response.data['error']['message'] == '2 campos con errores de validación.'
        assert 'email' in response.data['error']['details']
        assert 'phone' in response.data['error']['details']

    def test_app_validation_error(self):
        """Validar excepcion AppValidationError de common.exceptions."""
        exc = AppValidationError(message="Stock insuficiente", details={'available': 5})
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 400
        assert response.data['error']['code'] == 'VALIDATION_ERROR'
        assert response.data['error']['message'] == 'Stock insuficiente'
        assert response.data['error']['details'] == {'available': 5}

    def test_conflict_error(self):
        """Validar excepcion ConflictError."""
        exc = ConflictError(message="Registro duplicado", conflict_data={'sku': 'BOLT-10'})
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 409
        assert response.data['error']['code'] == 'CONFLICT'
        assert response.data['error']['message'] == 'Registro duplicado'

    def test_not_found_error(self):
        """Validar excepcion NotFoundError."""
        exc = NotFoundError(message="Producto no encontrado", resource_type="Product", resource_id=123)
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 404
        assert response.data['error']['code'] == 'NOT_FOUND'
        assert response.data['error']['details']['resource_type'] == 'Product'
        assert response.data['error']['details']['resource_id'] == 123

    def test_unhandled_500_error_does_not_leak_traceback_when_debug_false(self, settings):
        """CRÍTICO: Verificar que DEBUG=False no expone traceback ni exception_type."""
        settings.DEBUG = False
        exc = RuntimeError("Database connection string postgres://admin:secret@db/prod")
        context = {'request': None, 'view': DummyView()}

        response = custom_exception_handler(exc, context)

        assert response.status_code == 500
        assert response.data['success'] is False
        assert response.data['error']['code'] == 'INTERNAL_ERROR'
        assert response.data['error']['message'] == 'Error interno del servidor. Contacte soporte.'
        assert response.data['error']['details'] == {}
        assert 'traceback' not in response.data['error']['details']

    def _run_with_base_logging_spies(self, settings, exc):
        """Aplica base.LOGGING con handlers spy y devuelve los registros capturados."""
        captured = {'api_file': [], 'error_file': [], 'mail_admins': []}

        class SpyHandler(logging.Handler):
            def __init__(self, target, level=logging.NOTSET):
                super().__init__(level=level)
                self.target = target

            def emit(self, record):
                captured[self.target].append(record)

        log_cfg = copy.deepcopy(base_settings.LOGGING)
        log_cfg['handlers']['api_file'] = {'class': 'logging.NullHandler', 'level': 'INFO'}
        log_cfg['handlers']['error_file'] = {'class': 'logging.NullHandler', 'level': 'ERROR'}
        log_cfg['handlers']['mail_admins'] = {
            'class': 'logging.NullHandler',
            'level': 'ERROR',
            'filters': ['require_debug_false'],
        }

        previous_logging = copy.deepcopy(settings.LOGGING)
        try:
            logging.config.dictConfig(log_cfg)
            err_logger = logging.getLogger('api.errors')
            err_logger.handlers.clear()
            err_logger.addHandler(SpyHandler('api_file', level=logging.INFO))
            err_logger.addHandler(SpyHandler('error_file', level=logging.ERROR))

            mail_spy = SpyHandler('mail_admins', level=logging.ERROR)
            mail_spy.addFilter(RequireDebugFalse())
            err_logger.addHandler(mail_spy)

            settings.DEBUG = False
            response = custom_exception_handler(exc, {'request': None, 'view': DummyView()})
            return response, captured
        finally:
            logging.config.dictConfig(previous_logging)

    def test_4xx_handled_error_logs_warning_to_api_file_and_never_triggers_mail_admins_or_error_file(self, settings):
        """4xx se registra como WARNING en api_file y nunca alcanza error_file ni mail_admins."""
        exc = DRFValidationError({'field': ['inválido']})

        response, captured = self._run_with_base_logging_spies(settings, exc)

        assert response.status_code == 400
        assert len(captured['api_file']) == 1
        assert captured['api_file'][0].levelno == logging.WARNING
        assert response.data['error']['trace_id'] in captured['api_file'][0].getMessage()
        assert captured['error_file'] == []
        assert captured['mail_admins'] == []

    def test_5xx_unhandled_error_logs_to_api_file_error_file_and_mail_admins_when_debug_false(self, settings):
        """5xx no controlado con DEBUG=False llega a api_file, error_file y mail_admins."""
        exc = RuntimeError('boom')

        response, captured = self._run_with_base_logging_spies(settings, exc)

        assert response.status_code == 500
        assert len(captured['api_file']) == 1
        assert captured['api_file'][0].levelno == logging.ERROR
        assert len(captured['error_file']) == 1
        assert captured['error_file'][0].levelno == logging.ERROR
        assert len(captured['mail_admins']) == 1
        assert captured['mail_admins'][0].levelno == logging.ERROR
