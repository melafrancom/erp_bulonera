"""
afip/services/facturacion_service.py
=====================================
Servicio de alto nivel para facturación electrónica ARCA/AFIP.

Orquesta:
  1. Guarda contra ejecución dentro de transaction.atomic()
  2. Lock distribuido Redis fail-closed + micro-lock InnoDB por secuencia
  3. Conciliación previa de cualquier comprobante PENDIENTE vía FECompConsultar
  4. Commit de estado='PENDIENTE' y numero=K antes de invocar FECAESolicitar
  5. Registro write-ahead del CAE en LogARCA (XML redactado) antes de actualizar modelos
  6. Manejo explícito de 3 estados SOAP (sin reintentos ciegos post-envío)
"""

import logging
import threading
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction

from afip.clients.wsaa_client import WSAAClient
from afip.clients.wsfev1_client import GeneradorSolicitudFECAE, WSFEv1Client
from afip.models import (
    Comprobante,
    ConfiguracionARCA,
    LogARCA,
)
from afip.utils.exceptions import (
    ARCAException,
    ComprobantePendienteException,
    ConfiguracionARCAFaltanteException,
    WSAAException,
)
from afip.utils.log_sanitizer import redactar_xml_arca
from afip.utils.validators import validar_documento_cliente, validar_montos

logger = logging.getLogger(__name__)

# Locks locales exclusivamente para settings.test (LocMemCache carece de .lock()).
_LOCAL_TEST_LOCKS: dict = {}
_LOCAL_TEST_LOCKS_GUARD = threading.Lock()

EMISSION_LOCK_TIMEOUT_SEG = 240
EMISSION_LOCK_BLOCKING_SEG = 15


def _get_local_test_lock(lock_key: str) -> threading.RLock:
    with _LOCAL_TEST_LOCKS_GUARD:
        lock = _LOCAL_TEST_LOCKS.get(lock_key)
        if lock is None:
            lock = threading.RLock()
            _LOCAL_TEST_LOCKS[lock_key] = lock
        return lock


def _normalize_doc_nro(value) -> str:
    cleaned = str(value or '').replace('-', '').strip()
    return cleaned.lstrip('0') or '0'


class FacturacionService:
    """
    Servicio de facturación electrónica ARCA.

    Invariantes críticos:
      - Prohibido invocar emitir_comprobante() dentro de transaction.atomic().
      - Prohibido reintentar FECAESolicitar una vez enviado el request SOAP.
      - Todo request XML persistido en LogARCA pasa por redacción fail-closed.
    """

    def __init__(self, empresa_cuit: str):
        try:
            self.configuracion = ConfiguracionARCA.objects.get(
                empresa_cuit=empresa_cuit
            )
        except ConfiguracionARCA.DoesNotExist:
            raise ConfiguracionARCAFaltanteException(
                f"No hay configuración ARCA para CUIT {empresa_cuit}. "
                "Creá una desde el Admin Django en: /admin/afip/configuracionarca/add/"
            )

        if not self.configuracion.activo:
            raise ConfiguracionARCAFaltanteException(
                f"La configuración ARCA para {empresa_cuit} está desactivada. "
                "Activala desde el Admin Django."
            )

        self.empresa_cuit = empresa_cuit
        self.ambiente = self.configuracion.ambiente

        self.wsaa_client = WSAAClient(
            ambiente=self.ambiente,
            cert_path=self.configuracion.ruta_certificado,
            cuit=self.empresa_cuit,
        )
        self.wsfev1_client = WSFEv1Client(ambiente=self.ambiente)

        self._token: str = None
        self._sign: str = None

    # =========================================================================
    # API pública
    # =========================================================================

    def obtener_token_acceso(self, forzar_nuevo: bool = False) -> tuple:
        """
        Obtiene token WSAA (del cache o renovando si es necesario).

        Raises:
            WSAAException: si WSAA rechaza la solicitud.
        """
        if self._token and self._sign and not forzar_nuevo:
            return (self._token, self._sign)

        resultado = self.wsaa_client.obtener_ticket_acceso(
            servicio='wsfe',
            usar_cache=(not forzar_nuevo),
        )

        if not resultado['success']:
            self._log(tipo='WSAA_ERROR', error=resultado['error'])
            raise WSAAException(f"Error WSAA: {resultado['error']}")

        self._token = resultado['token']
        self._sign = resultado['sign']

        origen = "cache" if resultado.get('from_cache') else "nuevo"
        logger.info(f"[FacturacionService] Token WSAA obtenido ({origen})")
        self._log(tipo='WSAA_LOGIN', response_code=200)

        return (self._token, self._sign)

    def emitir_comprobante(self, comprobante_id: int) -> dict:
        """
        Emite un comprobante a ARCA bajo lock distribuido y contrato de 3 estados.

        # POR QUÉ: Se elimina el loop de reintentos post-envío porque ante un
        # timeout o IntegrityError local, reenviar FECAESolicitar con N+1 genera
        # comprobantes duplicados autorizados en ARCA.

        Raises:
            RuntimeError: Si se invoca dentro de un bloque transaction.atomic().
        """
        if connection.in_atomic_block:
            raise RuntimeError(
                "FacturacionService.emitir_comprobante no puede invocarse dentro de "
                "transaction.atomic(). Desacoplá la llamada de red de las transacciones BD."
            )

        try:
            comprobante = Comprobante.objects.select_related('empresa_cuit').get(
                id=comprobante_id
            )
        except Comprobante.DoesNotExist:
            return {
                'success': False,
                'outcome': 'REJECTED_BY_ARCA',
                'error': f"Comprobante {comprobante_id} no encontrado",
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': [],
            }

        try:
            self._validar_comprobante(comprobante)
        except (ValueError, ARCAException) as exc:
            error_msg = f"Validación local fallida: {exc}"
            self._log(tipo='FE_ERROR', comprobante=comprobante, error=error_msg)
            return {
                'success': False,
                'outcome': 'REJECTED_BY_ARCA',
                'error': error_msg,
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': [],
            }

        try:
            return self._emitir_una_vez(comprobante)
        except ComprobantePendienteException as exc:
            logger.warning(
                f"[FacturacionService] Emisión detenida fail-closed para "
                f"comprobante {comprobante_id}: {exc}"
            )
            return {
                'success': False,
                'outcome': 'UNCERTAIN',
                'error': str(exc),
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': [],
            }
        except ARCAException as exc:
            logger.error(
                f"[FacturacionService] Error ARCA/infra en comprobante {comprobante_id}: {exc}"
            )
            return {
                'success': False,
                'outcome': 'UNCERTAIN',
                'error': str(exc),
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': [],
            }
        except Exception as exc:
            logger.exception(
                f"[FacturacionService] Error inesperado emitiendo comprobante {comprobante_id}: {exc}"
            )
            return {
                'success': False,
                'outcome': 'UNCERTAIN',
                'error': str(exc),
                'cae': None,
                'fecha_vto_cae': None,
                'motivos_obs': [],
            }

    def conciliar_comprobante_pendiente(self, comprobante_id: int) -> dict:
        """
        Verifica en ARCA (FECompConsultar) el estado real de un comprobante PENDIENTE.

        Efectos secundarios:
            - Si ARCA confirma AUTORIZADO y coinciden doc/importe/fecha: escribe
              LogARCA(FE_CONSULTAR) write-ahead y marca AUTORIZADO.
            - Si ARCA responde código 602 y UltNro == numero - 1: libera numero=None
              y marca RECHAZADO.
            - Si el resultado es incierto o hay discrepancia de datos: lanza
              ComprobantePendienteException (fail-closed).
        """
        if connection.in_atomic_block:
            raise RuntimeError(
                "conciliar_comprobante_pendiente no puede invocarse dentro de "
                "transaction.atomic()."
            )

        comprobante = Comprobante.objects.select_related('empresa_cuit').get(pk=comprobante_id)
        if comprobante.estado == 'AUTORIZADO' and comprobante.cae:
            return {
                'success': True,
                'outcome': 'AUTHORIZED',
                'cae': comprobante.cae,
                'fecha_vto_cae': comprobante.fecha_vto_cae,
                'error': None,
                'motivos_obs': [],
            }

        token, sign = self._obtener_token_con_renovacion_unica()
        lock_key = (
            f"arca_emit:{self.empresa_cuit}:{self.ambiente}:"
            f"{comprobante.punto_venta}:{comprobante.tipo_compr}"
        )
        with self._adquirir_lock_emision(lock_key):
            comprobante.refresh_from_db()
            if comprobante.estado == 'AUTORIZADO' and comprobante.cae:
                return {
                    'success': True,
                    'outcome': 'AUTHORIZED',
                    'cae': comprobante.cae,
                    'fecha_vto_cae': comprobante.fecha_vto_cae,
                    'error': None,
                    'motivos_obs': [],
                }
            return self._conciliar_comprobante_pendiente(comprobante, token, sign)

    def consultar_ultimo_numero(self, tipo_compr: int) -> dict:
        """
        Consulta el último número de comprobante autorizado en ARCA para este
        punto de venta y tipo de comprobante.
        """
        try:
            token, sign = self.obtener_token_acceso()
            resultado = self.wsfev1_client.fe_cae_consultar_ult_nro(
                token=token,
                sign=sign,
                cuit=self.empresa_cuit,
                punto_venta=self.configuracion.punto_venta,
                tipo_compr=tipo_compr,
            )

            if resultado['success']:
                resultado['proximo_numero'] = (resultado['ultimo_numero'] or 0) + 1
                logger.info(
                    f"[FacturacionService] Último número tipo {tipo_compr}: "
                    f"{resultado['ultimo_numero']} → próximo: {resultado['proximo_numero']}"
                )

            return resultado

        except Exception as exc:
            logger.exception(f"[FacturacionService] Error consultando último número: {exc}")
            return {'success': False, 'error': str(exc), 'ultimo_numero': None}

    # =========================================================================
    # Métodos privados
    # =========================================================================

    def _obtener_token_con_renovacion_unica(self) -> tuple:
        """Permite a lo sumo 1 renovación WSAA antes de enviar cualquier SOAP de emisión."""
        try:
            return self.obtener_token_acceso()
        except WSAAException:
            logger.warning("[FacturacionService] Token WSAA inválido; reintentando login una vez.")
            self._token = None
            self._sign = None
            return self.obtener_token_acceso(forzar_nuevo=True)

    @contextmanager
    def _adquirir_lock_emision(
        self,
        lock_key: str,
        timeout: int = EMISSION_LOCK_TIMEOUT_SEG,
        blocking_timeout: int = EMISSION_LOCK_BLOCKING_SEG,
    ):
        """
        Lock por secuencia (empresa, ambiente, punto_venta, tipo_compr).

        # REGLA: En producción (AFIP_REQUIRE_REDIS_LOCK=True) falla cerrado si
        # Redis no está disponible o no se adquiere el lock en el plazo fijado.
        """
        require_redis = getattr(settings, 'AFIP_REQUIRE_REDIS_LOCK', True)

        if require_redis:
            if not hasattr(cache, 'lock'):
                raise ARCAException(
                    "Lock distribuido ARCA no disponible (cache sin soporte .lock()). "
                    "Emisión abortada de forma segura."
                )
            try:
                lock = cache.lock(lock_key, timeout=timeout)
                acquired = lock.acquire(blocking=True, blocking_timeout=blocking_timeout)
            except Exception as exc:
                logger.critical(
                    f"[FacturacionService] Fallo Redis adquiriendo lock '{lock_key}': {exc}"
                )
                raise ARCAException(
                    "Lock distribuido ARCA no disponible — emisión abortada de forma segura."
                ) from exc

            if not acquired:
                raise ComprobantePendienteException(
                    "Hay otra emisión en curso para este punto de venta y tipo de comprobante. "
                    "Reintentá en unos segundos."
                )

            try:
                yield
            finally:
                try:
                    lock.release()
                except Exception as exc:
                    logger.warning(
                        f"[FacturacionService] No se pudo liberar lock '{lock_key}': {exc}"
                    )
        else:
            local_lock = _get_local_test_lock(lock_key)
            acquired = local_lock.acquire(timeout=blocking_timeout)
            if not acquired:
                raise ComprobantePendienteException(
                    "Hay otra emisión en curso en este proceso."
                )
            try:
                yield
            finally:
                local_lock.release()

    def _emitir_una_vez(self, comprobante: Comprobante) -> dict:
        """Ejecuta una única emisión serializada con conciliación previa y write-ahead."""
        # 1. Obtener token WSAA antes del lock (única operación con 1 reintento permitido)
        token, sign = self._obtener_token_con_renovacion_unica()

        lock_key = (
            f"arca_emit:{self.empresa_cuit}:{self.ambiente}:"
            f"{comprobante.punto_venta}:{comprobante.tipo_compr}"
        )
        with self._adquirir_lock_emision(lock_key):
            comprobante.refresh_from_db()

            # Idempotencia: si ya fue autorizado mientras esperábamos el lock
            if comprobante.estado == 'AUTORIZADO' and comprobante.cae:
                return {
                    'success': True,
                    'outcome': 'AUTHORIZED',
                    'cae': comprobante.cae,
                    'fecha_vto_cae': comprobante.fecha_vto_cae,
                    'error': None,
                    'motivos_obs': [],
                }

            # 2. Si este mismo comprobante quedó PENDIENTE con número asignado, conciliar primero
            if comprobante.estado == 'PENDIENTE' and comprobante.numero:
                rec = self._conciliar_comprobante_pendiente(comprobante, token, sign)
                if rec['outcome'] == 'AUTHORIZED':
                    return rec
                comprobante.refresh_from_db()

            # 3. Conciliar cualquier hermano PENDIENTE en la misma secuencia antes de avanzar
            hermanos_pendientes = Comprobante.objects.filter(
                empresa_cuit_id=self.empresa_cuit,
                punto_venta=comprobante.punto_venta,
                tipo_compr=comprobante.tipo_compr,
                estado='PENDIENTE',
            ).exclude(pk=comprobante.pk).order_by('id')

            for hermano in hermanos_pendientes:
                self._conciliar_comprobante_pendiente(hermano, token, sign)

            # 4. Consultar último número autorizado en ARCA
            resultado_nro = self.wsfev1_client.fe_cae_consultar_ult_nro(
                token=token,
                sign=sign,
                cuit=self.empresa_cuit,
                punto_venta=comprobante.punto_venta,
                tipo_compr=comprobante.tipo_compr,
            )
            if not resultado_nro['success']:
                return {
                    'success': False,
                    'outcome': 'UNCERTAIN',
                    'error': f"No se pudo obtener el último número de ARCA: {resultado_nro['error']}",
                    'cae': None,
                    'fecha_vto_cae': None,
                    'motivos_obs': [],
                }

            proximo_numero = (resultado_nro['ultimo_numero'] or 0) + 1
            logger.info(
                f"[FacturacionService] Próximo número para tipo {comprobante.tipo_compr} "
                f"PtoVta {comprobante.punto_venta}: {proximo_numero}"
            )

            # 5. Micro-transacción InnoDB: grabar PENDIENTE + numero=K ANTES del SOAP
            # POR QUÉ: Si el worker cae o hay timeout, el número intentado K queda
            # persistido para su verificación exacta mediante FECompConsultar.
            with transaction.atomic():
                ConfiguracionARCA.objects.select_for_update().get(pk=self.empresa_cuit)
                if Comprobante.objects.filter(
                    empresa_cuit_id=self.empresa_cuit,
                    punto_venta=comprobante.punto_venta,
                    tipo_compr=comprobante.tipo_compr,
                    estado='PENDIENTE',
                ).exclude(pk=comprobante.pk).exists():
                    raise ComprobantePendienteException(
                        "Existe otro comprobante PENDIENTE sin conciliar en esta secuencia."
                    )
                comprobante.numero = proximo_numero
                comprobante.estado = 'PENDIENTE'
                comprobante.save(update_fields=['numero', 'estado', 'actualizado_en'])

            # 6. Construir SOAP real y versión redactada para auditoría
            generador = GeneradorSolicitudFECAE(
                punto_venta=comprobante.punto_venta,
                tipo_compr=comprobante.tipo_compr,
                cuit_empresa=self.empresa_cuit,
                concepto=self._determinar_concepto(comprobante),
            )
            generador.agregar_comprobante(comprobante)
            soap_real = self.wsfev1_client._construir_soap_fe_cae_solicitar(
                token, sign, self.empresa_cuit, generador
            )
            soap_redacted = self.wsfev1_client._construir_soap_fe_cae_solicitar(
                '[REDACTED]', '[REDACTED]', self.empresa_cuit, generador
            )

            logger.info(
                f"[FacturacionService] Enviando {comprobante.numero_completo} "
                f"→ WSFEv1 ({self.ambiente})"
            )

            resultado = self.wsfev1_client.fe_cae_solicitar(
                token=token,
                sign=sign,
                cuit=self.empresa_cuit,
                generador=generador,
                soap=soap_real,
            )

            # Compatibilidad con mocks heredados que no informan 'outcome'
            outcome = resultado.get('outcome')
            if outcome is None:
                if resultado.get('success'):
                    outcome = 'AUTHORIZED'
                elif resultado.get('motivos_obs'):
                    outcome = 'REJECTED_BY_ARCA'
                else:
                    outcome = 'UNCERTAIN'

            # 7. Procesar respuesta según contrato de 3 estados
            if outcome == 'AUTHORIZED':
                # WRITE-AHEAD: persistir CAE y XML redactado en LogARCA ANTES de
                # actualizar Comprobante, para no perder nunca evidencia ante fallos BD.
                self._log(
                    tipo='FE_AUTORIZAR',
                    comprobante=comprobante,
                    request_xml=soap_redacted,
                    response_code=200,
                    response_xml=resultado.get('respuesta_completa', ''),
                )
                logger.info(
                    "[FacturacionService] CAE obtenido write-ahead: "
                    "comprobante_id=%s pv=%s tipo=%s nro=%s cae=%s vto=%s",
                    comprobante.id,
                    comprobante.punto_venta,
                    comprobante.tipo_compr,
                    comprobante.numero,
                    resultado['cae'],
                    resultado['fecha_vto_cae'],
                )
                comprobante.marcar_como_autorizado(
                    cae=resultado['cae'],
                    fecha_vto_cae=resultado['fecha_vto_cae'],
                    respuesta_json={
                        'cae': resultado['cae'],
                        'vencimiento': str(resultado['fecha_vto_cae']),
                        'advertencias': resultado.get('advertencias', []),
                    },
                )
                return {
                    'success': True,
                    'outcome': 'AUTHORIZED',
                    'cae': resultado.get('cae'),
                    'fecha_vto_cae': resultado.get('fecha_vto_cae'),
                    'error': None,
                    'motivos_obs': [],
                }

            error_msg = resultado.get('error', 'Error desconocido')
            self._log(
                tipo='FE_ERROR',
                comprobante=comprobante,
                request_xml=soap_redacted,
                error=error_msg,
                response_xml=resultado.get('respuesta_completa', ''),
            )

            if outcome == 'REJECTED_BY_ARCA':
                attempted = comprobante.numero
                comprobante.marcar_como_rechazado(
                    error_msg=error_msg,
                    respuesta_json={
                        'error': error_msg,
                        'observaciones': resultado.get('motivos_obs', []),
                        'attempted_number': attempted,
                    },
                    liberar_numero=True,
                )
                logger.error(
                    f"[FacturacionService] Rechazo definitivo ARCA "
                    f"(attempted_number={attempted} liberado): {error_msg}"
                )
                return {
                    'success': False,
                    'outcome': 'REJECTED_BY_ARCA',
                    'cae': None,
                    'fecha_vto_cae': None,
                    'error': error_msg,
                    'motivos_obs': resultado.get('motivos_obs', []),
                }

            # outcome == 'UNCERTAIN': jamás liberar número ni reemitir; 1 verificación inmediata
            logger.warning(
                f"[FacturacionService] Resultado INCIERTO para comprobante "
                f"{comprobante.numero_completo}: {error_msg}. Verificando en ARCA..."
            )
            try:
                rec = self._conciliar_comprobante_pendiente(comprobante, token, sign)
                if rec['outcome'] in ('AUTHORIZED', 'REJECTED_BY_ARCA'):
                    return rec
            except Exception as rec_exc:
                logger.warning(
                    f"[FacturacionService] Conciliación inmediata no resuelta para "
                    f"{comprobante.numero_completo} (permanece PENDIENTE): {rec_exc}"
                )

            return {
                'success': False,
                'outcome': 'UNCERTAIN',
                'cae': None,
                'fecha_vto_cae': None,
                'error': error_msg,
                'motivos_obs': resultado.get('motivos_obs', []),
            }

    def _conciliar_comprobante_pendiente(
        self,
        comprobante: Comprobante,
        token: str,
        sign: str,
    ) -> dict:
        """
        Resuelve un comprobante PENDIENTE consultando FECompConsultar en ARCA.

        # CUIDADO: Nunca adopta un CAE sin validar coincidencia de tipo/número
        # de documento, importe total (±0.01) y fecha de comprobante.
        """
        if not comprobante.numero:
            comprobante.marcar_como_rechazado(
                error_msg=(
                    "Comprobante en PENDIENTE sin número asignado "
                    "(no enviado a ARCA). Liberado para reintento."
                ),
                respuesta_json={'reconciliacion': 'sin_numero'},
                liberar_numero=True,
            )
            return {
                'success': False,
                'outcome': 'REJECTED_BY_ARCA',
                'cae': None,
                'fecha_vto_cae': None,
                'error': comprobante.error_msg,
                'motivos_obs': [],
            }

        res = self.wsfev1_client.fe_comp_consultar(
            token=token,
            sign=sign,
            cuit=self.empresa_cuit,
            punto_venta=comprobante.punto_venta,
            tipo_compr=comprobante.tipo_compr,
            cbte_nro=comprobante.numero,
        )
        outcome = res.get('outcome', 'UNCERTAIN')

        if outcome == 'AUTHORIZED':
            doc_tipo_ok = (
                res.get('doc_tipo') is not None
                and int(res['doc_tipo']) == int(comprobante.doc_cliente_tipo)
            )
            doc_nro_ok = (
                _normalize_doc_nro(res.get('doc_nro'))
                == _normalize_doc_nro(comprobante.doc_cliente)
            )
            total_arca = res.get('imp_total')
            total_ok = (
                total_arca is not None
                and abs(Decimal(str(total_arca)) - comprobante.monto_total) <= Decimal('0.01')
            )
            fecha_ok = res.get('fecha_cbte') == comprobante.fecha_compr

            if not (doc_tipo_ok and doc_nro_ok and total_ok and fecha_ok):
                logger.critical(
                    "[FacturacionService] DISCREPANCIA EN FECompConsultar para "
                    "comprobante_id=%s nro=%s (doc_tipo_ok=%s doc_nro_ok=%s total_ok=%s fecha_ok=%s). "
                    "Frenando secuencia fail-closed.",
                    comprobante.id,
                    comprobante.numero_completo,
                    doc_tipo_ok,
                    doc_nro_ok,
                    total_ok,
                    fecha_ok,
                )
                raise ComprobantePendienteException(
                    f"El comprobante {comprobante.numero_completo} en ARCA no coincide "
                    f"con el registro local. Revisión manual obligatoria."
                )

            # Write-ahead antes de actualizar Comprobante
            self._log(
                tipo='FE_CONSULTAR',
                comprobante=comprobante,
                response_code=200,
                response_xml=res.get('respuesta_completa', ''),
            )
            logger.info(
                "[FacturacionService] CAE recuperado vía FECompConsultar (write-ahead): "
                "comprobante_id=%s pv=%s tipo=%s nro=%s cae=%s vto=%s",
                comprobante.id,
                comprobante.punto_venta,
                comprobante.tipo_compr,
                comprobante.numero,
                res['cae'],
                res['fecha_vto_cae'],
            )
            comprobante.marcar_como_autorizado(
                cae=res['cae'],
                fecha_vto_cae=res['fecha_vto_cae'],
                respuesta_json={
                    'cae': res['cae'],
                    'vencimiento': str(res['fecha_vto_cae']),
                    'reconciliacion': 'fe_comp_consultar',
                },
            )
            return {
                'success': True,
                'outcome': 'AUTHORIZED',
                'cae': res['cae'],
                'fecha_vto_cae': res['fecha_vto_cae'],
                'error': None,
                'motivos_obs': [],
            }

        if outcome == 'NOT_FOUND':
            ult = self.wsfev1_client.fe_cae_consultar_ult_nro(
                token=token,
                sign=sign,
                cuit=self.empresa_cuit,
                punto_venta=comprobante.punto_venta,
                tipo_compr=comprobante.tipo_compr,
            )
            if ult.get('success') and int(ult.get('ultimo_numero') or 0) == (comprobante.numero - 1):
                attempted = comprobante.numero
                error_msg = (
                    f"Comprobante {comprobante.numero_completo} no registrado en ARCA "
                    f"(código 602) con UltNro={ult.get('ultimo_numero')}. Número liberado."
                )
                comprobante.marcar_como_rechazado(
                    error_msg=error_msg,
                    respuesta_json={
                        'attempted_number': attempted,
                        'reconciliacion': 'not_found_602',
                    },
                    liberar_numero=True,
                )
                return {
                    'success': False,
                    'outcome': 'REJECTED_BY_ARCA',
                    'cae': None,
                    'fecha_vto_cae': None,
                    'error': error_msg,
                    'motivos_obs': res.get('motivos_obs', []),
                }

            raise ComprobantePendienteException(
                f"ARCA reportó 602 para {comprobante.numero_completo}, pero "
                f"UltNro ({ult.get('ultimo_numero')}) no coincide con "
                f"{comprobante.numero - 1}. Revisión manual obligatoria."
            )

        raise ComprobantePendienteException(
            f"No se pudo verificar el estado de {comprobante.numero_completo} en ARCA: "
            f"{res.get('error')}. La secuencia permanece bloqueada de forma segura."
        )

    def _validar_comprobante(self, comprobante: Comprobante) -> None:
        """
        Valida el comprobante antes de enviarlo a ARCA.
        Lanza ValueError o ARCAException si hay problemas.
        """
        if comprobante.estado not in ('BORRADOR', 'PENDIENTE', 'RECHAZADO'):
            raise ComprobantePendienteException(
                f"El comprobante {comprobante.numero_completo} está en estado "
                f"'{comprobante.estado}' y no se puede reenviar."
            )

        if not comprobante.renglones.exists():
            raise ValueError(
                f"El comprobante {comprobante.numero_completo} no tiene líneas de detalle"
            )

        validar_montos(
            comprobante.monto_neto,
            comprobante.monto_iva,
            comprobante.monto_total,
        )

        validar_documento_cliente(
            comprobante.doc_cliente_tipo,
            comprobante.doc_cliente,
        )

        if comprobante.fecha_compr > date.today():
            raise ValueError(
                f"La fecha del comprobante ({comprobante.fecha_compr}) no puede ser futura"
            )

        if str(comprobante.empresa_cuit_id) != str(self.empresa_cuit):
            raise ValueError(
                f"El comprobante pertenece a CUIT {comprobante.empresa_cuit_id}, "
                f"pero el servicio se inicializó con {self.empresa_cuit}"
            )

        logger.debug(
            f"[FacturacionService] Comprobante validado: {comprobante.numero_completo}"
        )

    @staticmethod
    def _determinar_concepto(comprobante: Comprobante) -> int:
        return 1  # 1=Productos, 2=Servicios, 3=Productos y Servicios

    def _log(self, tipo: str, comprobante=None, **kwargs) -> None:
        try:
            if kwargs.get('response_xml') is None:
                kwargs['response_xml'] = ''

            if kwargs.get('request_xml'):
                kwargs['request_xml'] = redactar_xml_arca(
                    kwargs['request_xml'],
                    secrets=(self._token or '', self._sign or ''),
                )

            LogARCA.objects.create(
                tipo=tipo,
                cuit=self.empresa_cuit,
                servicio='wsfe',
                comprobante=comprobante,
                **kwargs,
            )
        except Exception as exc:
            logger.error(f"[FacturacionService] No se pudo guardar LogARCA: {exc}")
