---
type: app
domain: afip
app: afip
status: active
updated: 2026-12-23
summary: "Integración SOAP criptográfica con AFIP/ARCA: WSAA (PKCS#7), WSFEv1, Padrón A5, AFIPTLSAdapter, señales, cola afip y LogARCA inmutable."
tags: [obsidian/app, domain/afip]
---

# 📦 Módulo AFIP — Cerebro Local

> **Mapa neuronal:** **Docs internas:** [wsaa_soap_protocol](docs/wsaa_soap_protocol.md) | **Módulos relacionados:** [bills](../bills/README.md) · [sales](../sales/README.md) · [customers](../customers/README.md) · [core](../core/README.md) · [common](../common/README.md) · [erp_crm_bulonera](../erp_crm_bulonera/README.md) · [SecurityChecklist](../SecurityChecklist.md)
> **Flujos transversales (local):** `_COMMUNITY_ARCA WSAA Auth and SOAP Clients.md` · `_COMMUNITY_Electronic Invoicing and Credit Notes.md` · `_COMMUNITY_Customer Tax and Padron ARCA Sync.md`

## 🎯 Propósito
Encapsula la integración SOAP de bajo nivel con **AFIP / ARCA**: autenticación WSAA (CMS PKCS#7 vía OpenSSL), transporte nativo (`ElementTree`, `requests`, `AFIPTLSAdapter` con `DEFAULT:@SECLEVEL=1` sobre `*.afip.gov.ar` y `verify=True`), facturación WSFEv1, Padrón A5 (`ws_sr_constancia_inscripcion`, `getPersona_v2`), señales (`afip/signals.py`), cola Celery `afip` y bitácora inmutable `LogARCA` (RG 2485/2008).

*Archivos deprecados:* `afip/urls.py` y `afip/views.py` en la raíz están vacíos y sin uso; las rutas vigentes viven en `afip/api/urls/urls.py` y `afip/web/urls/urls.py`.

## 🔗 Dependencias y Grafo
* **Consume de:**
  * [`sales`](../sales/README.md): FK `Comprobante.sale` y actualización de `Sale.fiscal_status`.
  * [`bills`](../bills/README.md): sincroniza `Invoice` desde `afip/signals.py` y `afip/tasks.py`.
  * [`core`](../core/README.md): `manager_required` y `NotificationService.notify_afip_error`.
  * [`common`](../common/README.md): `ModulePermission` en vistas API.
* **Es consumido por:**
  * [`bills`](../bills/README.md): `FacturacionService`, `emitir_comprobante_async`, `ConfiguracionARCA`, `Comprobante`, `ComprobRenglon`, `fiscal_utils`.
  * [`customers`](../customers/README.md): `sincronizar_condicion_iva` (`ConfiguracionARCA`, `WSAAClient`, `WSPadronClient`).
  * [`sales`](../sales/README.md): lee `ConfiguracionARCA.punto_venta` para tiques manuales.
  * [`core`](../core/README.md): `notify_afip_error` enlaza a `afip_web:log_list`.
  * [`erp_crm_bulonera`](../erp_crm_bulonera/README.md): rutas, `CELERY_TASK_ROUTES` (`afip.tasks.*` → cola `afip`) y `CELERY_BEAT_SCHEDULE`.

## 🛠️ Modelos Clave (`models.py`) y Admin (`admin.py`)
Los cinco modelos heredan directamente de `models.Model` (no de `common.BaseModel`) por su rol de infraestructura fiscal. Migraciones: `0001_initial`..`0006_alter_comprobante_doc_cliente_tipo`.

* **`TipoComprob` / `TipoDocumento`** (`IntEnum`): comprobantes `1/2/3/6/7/8/81/82/83`; documentos `80=CUIT`, `86=CUIL`, `96=DNI`, `99=SIN_IDENTIFICAR`.
* **`ConfiguracionARCA`**: PK `empresa_cuit`, `ambiente` (`homologacion`|`produccion`), `ruta_certificado`, `password_certificado`, `razon_social`, `email_contacto`, `punto_venta`, `activo`.
* **`WSAAToken`**: único por `(cuit, servicio, ambiente)`; `servicio` (`max_length=50`, migración `0003`: `wsfe|wsfe_v2|ws_sr_constancia_inscripcion`). Métodos: `esta_vigente()` (margen 5 min), `tiempo_restante()`, `obtener_token_vigente()`, `guardar_token()`.
* **`Comprobante`**: `empresa_cuit`, `sale` FK, `tipo_compr`, `punto_venta`, `numero`, `fecha_compr`, `cbte_asoc_*`, `fecha_vto_pago`, `doc_cliente_*`, `razon_social_cliente`, `condicion_iva_receptor` (RG 5616), montos, `cae`, `fecha_vto_cae`, `estado` (`BORRADOR|PENDIENTE|AUTORIZADO|RECHAZADO`), `respuesta_arca_json`, `error_msg`, `usuario_creacion`. Métodos: `puede_emitirse()`, `marcar_como_enviado()`, `marcar_como_autorizado()`, `marcar_como_rechazado()`.
* **`ComprobRenglon`**: `precio_unitario` (16,6 dec., migración `0004`), `calcular_iva()`.
* **`LogARCA`**: append-only (`WSAA_LOGIN|WSAA_ERROR|FE_AUTORIZAR|FE_ERROR|FE_CONSULTAR`), `request_xml`, `response_xml`, `response_code`, `error`, FK `comprobante`.
* **Admin (`afip/admin.py`, subclases de ModelAdmin):** `ConfiguracionARCAAdmin`, `WSAATokenAdmin` (campos sensibles read-only en edición), `ComprobanteAdmin` (bloquea borrado en `AUTORIZADO`; resto exige `is_superuser`), `ComprobRenglonAdmin` (`has_delete_permission=False`), `LogARCAAdmin` (`has_add_permission=False`, `has_delete_permission=False`, RG 2485/2008).

## ⚡ Servicios, Clientes, Señales y Tareas
* `AFIPTLSAdapter` / `crear_session_afip()` (`clients/ssl_adapter.py`): subclase de HTTPAdapter que fija `DEFAULT:@SECLEVEL=1` solo en los 6 hosts `*.afip.gov.ar` (DH 1024-bit OpenSSL 3.0+, `verify=True`). Ver [wsaa_soap_protocol](docs/wsaa_soap_protocol.md).
* `WSAAClient` + `generar_login_ticket_request` / `firmar_xml_cms` / `construir_login_request_soap` (`clients/wsaa_client.py`): TRA UTC-3, firma `openssl cms -sign -nodetach -nosmimecap -outform DER` y caché en `WSAAToken`. Ver [wsaa_soap_protocol](docs/wsaa_soap_protocol.md).
* `WSFEv1Client` + `GeneradorSolicitudFECAE` (`clients/wsfev1_client.py`): `fe_cae_solicitar` y `fe_cae_consultar_ult_nro` (alícuotas `0/2.5/5/10.5/21/27%`, `CbtesAsoc`, `CondicionIVAReceptorId`).
* `WSPadronClient.get_persona(...)` (`clients/ws_padron_client.py`): operación SOAP `getPersona_v2` en Padrón A5; mapea impuestos `AC`/`ACTIVO` a `RI`/`MONO`/`EX`/`CF`.
* `FacturacionService(empresa_cuit)` (`services/facturacion_service.py`): `obtener_token_acceso`, `emitir_comprobante` (`REINTENTOS_MAX=3`, backoff `2**intento`, `cache.lock` `timeout=90` con fallback `nullcontext`, `numero` en memoria hasta obtener CAE) y `consultar_ultimo_numero`; registra `LogARCA`.
* `consultar_padron_afip(cuit, ambiente=None)` (`services/padron_service.py`): resuelve `ConfiguracionARCA` activa, token WSAA separado (`ws_sr_constancia_inscripcion`) y `WSPadronClient.get_persona`.
* `verificar_certificados_arca(dias_alerta=30)` (`services/certificado_service.py`): verifica `notAfter` en UTC vía OpenSSL para todas las `ConfiguracionARCA` activas (compartido por `afip_renovar_certificado` y Celery Beat).
* `utils/`: `exceptions.py` (`ARCAException`, `WSAAException`, `WSFEException`, `CertificadoInvalidoException`, `ComprobanteDuplicadoException`, `ComprobantePendienteException`, `ConfiguracionARCAFaltanteException`); `fiscal_utils.py` (`determinar_tipo_comprobante`, `mapear_alicuota_iva`, `mapear_tipo_documento`, `determinar_concepto`); `validators.py` (`validar_cuit`, `validar_numero_comprobante`, `validar_documento_cliente`, `validar_email`, `validar_montos`).
* `sync_comprobante_estado` (`signals.py`, `post_save` en `Comprobante` vía `AfipConfig.ready()`): propaga `AUTORIZADO`/`RECHAZADO` a `bills.Invoice` y `sales.Sale.fiscal_status`; ante rechazos dispara `NotificationService.notify_afip_error`.
* `tasks.py` (cola Celery **`afip`**): `emitir_comprobante_async` (`afip.emitir_comprobante`, `max_retries=3`, `BACKOFF_CELERY=60`), `renovar_tokens_expirados` (Beat 30 min, ventana `<= 2h`), `consultar_ultimo_numero_async` (`afip.consultar_ultimo_numero`), `reconciliar_comprobantes_pendientes` (Beat 15 min) y `verificar_certificados_arca_task` (`afip.verificar_certificados_arca`, Beat diaria `06:00`, alerta `mail_admins`).

## 🌐 Vistas y APIs
### REST API (`api/urls/urls.py`, `app_name='afip_api'`)
Base URL: `/api/v1/afip/` (`APIView` + `IsAuthenticated` + `ModulePermission` `can_manage_bills`):
* `POST /api/v1/afip/emitir/` (`EmitirComprobanteView`, `EmitirComprobanteInputSerializer`) - emite comprobante `BORRADOR`.
* `GET /api/v1/afip/ultimo-numero/` (`ConsultarUltimoNumeroView`, `ConsultarUltimoNumeroInputSerializer`) - último número autorizado.
* `GET /api/v1/afip/comprobante/<int:comprobante_id>/` (`ObtenerComprobanteView`) - detalle y CAE (`check_object_permissions`).

### Vistas Web (`web/urls/urls.py`, `app_name='afip_web'`)
Base URL: `/afip/`:
* *`@manager_required`:* `GET /afip/dashboard/` (`afip_dashboard`), `POST /afip/config/<str:pk>/obtener-token/` (`solicitar_token_wsaa`), `GET /afip/consultar-cuit/` (`consultar_cuit`), `GET /afip/api/padron/<str:cuit>/` (`api_consultar_cuit`).
* *`LoginRequiredMixin` + `AdminRequiredMixin` (`role == 'admin'` o `is_manager`):* `GET/POST /afip/config/nueva/` (`ConfiguracionCreateView`), `GET/POST /afip/config/<str:pk>/editar/` (`ConfiguracionUpdateView`, `descubrir_certificados_pem()` en `/app/afip/certs`, fallback `/var/www/erp/src/afip/certs`), `GET /afip/logs/` (`LogListView`, pag. `30`), `GET /afip/logs/<int:pk>/` (`LogDetailView`).
* *Debug (`afip/api/debug.py` en `afip_web`):* `GET /afip/api/debug/padron/` (`debug_padron_xml`, `IsAuthenticated` + `@staff_member_required` + `settings.DEBUG=True`; redacta `token`/`sign`).

## 🛠️ Comandos, Fixtures, Docs (`docs/`) y Tests
* **Comandos (`docker-compose exec web python manage.py ...`):** `afip_check_config`, `afip_consultar_cae`, `afip_create_config`, `afip_emitir_test`, `afip_obtener_token`, `afip_renovar_certificado`, `afip_smoke_test`, `afip_test_homologacion`, `afip_test_padron`.
* **Fixtures y WSDLs:** `fixtures/configuracion_arca_homo.json`, `fixtures/tipos_comprobantes.json` (vacío); `wsdl.xml` y `wsdl_padron.xml` (referencia estática no leída en runtime).
* **Doc interna:** [Autenticación WSAA y Protocolo SOAP](docs/wsaa_soap_protocol.md).
* **Tests (`afip/tests/`, `47` `def test_`, solo bajo pedido en Docker `web`):** `test_e2e_flow.py` (`2`), `test_padron.py` (`4`), `test_services.py` (`2`), `test_web.py` (`14`), `test_wsaa.py` (`13`), `test_wsfev1.py` (`12`).
