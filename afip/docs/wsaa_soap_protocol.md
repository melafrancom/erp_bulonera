---
type: architecture
domain: afip
apps: [afip, bills]
status: active
updated: 2026-12-23
summary: "Protocolo de autenticación WSAA, firma PKCS#7, AFIPTLSAdapter SECLEVEL=1, WSDLs estáticos de referencia, endpoints ARCA y LogARCA inmutable."
tags: [obsidian/architecture, domain/afip]
---

# 🔑 Autenticación WSAA y Protocolo SOAP

> **Mapa neuronal:** **Módulo:** [afip](../README.md) | **Relacionados:** [bills](../../bills/README.md) · [afip_integration](../../bills/docs/afip_integration.md) · [customers](../../customers/README.md)

Este documento detalla el mecanismo de autenticación criptográfica de **BULONERA ERP** con la AFIP / ARCA, cubriendo el ciclo del WSAA (Web Service de Autenticación y Autorización), el transporte SOAP nativo con TLS adaptado y el registro inmutable `LogARCA`.

---

## 🔒 Gestión de Certificados y Claves Privadas

La comunicación con los servicios web de la AFIP exige el uso de firmas criptográficas basadas en certificados X.509 y claves privadas RSA generadas oficialmente:

*   **Ruta de Certificados:** Configurada en `ConfiguracionARCA.ruta_certificado` (típicamente mapeada dentro de Docker en `/app/afip/certs/` en modo de solo lectura `:ro`).
*   **Archivos PEM:** Contienen la combinación del certificado público de la empresa y la clave privada RSA correspondiente.
*   **Ambientes:**
    *   `homologacion` (Pruebas): Utiliza la clave y certificado provistos por AFIP en su sandbox fiscal.
    *   `produccion` (Producción): Utiliza credenciales reales asociadas al CUIT de **MELA MIGUEL ANGEL** delegadas a través del Administrador de Relaciones de la AFIP.

---

## 🎟️ Ciclo de Autenticación WSAA

La AFIP no utiliza autenticación por API Keys tradicionales. En su lugar, implementa un esquema de tickets de acceso temporales:

```mermaid
sequenceDiagram
    participant ERP as Bulonera ERP
    participant WSAA as AFIP WSAA
    participant WSFE as AFIP WSFEv1

    ERP->>ERP: Generar XML TRA (UTC-3 sin DST)
    ERP->>ERP: Firmar TRA con OpenSSL CMS (PKCS#7 DER)
    ERP->>WSAA: Enviar TRA firmado (SOAP loginCms)
    WSAA->>WSAA: Validar Firma y Certificado
    WSAA-->>ERP: Retorna Token + Sign (XML escapado)
    ERP->>ERP: Cachear en WSAAToken (12h, margen 5 min)
    
    Note over ERP: Operaciones de Facturación / Padrón
    ERP->>WSFE: Enviar solicitud (Token + Sign + CUIT)
    WSFE-->>ERP: Retorna CAE / Datos Padrón
```

1.  **Ticket de Requerimiento de Acceso (TRA):**
    `afip/clients/wsaa_client.py::generar_login_ticket_request` genera el XML `loginTicketRequest` sin declaración `<?xml ...?>`, con `uniqueId`, marcas temporales en horario de Argentina (**UTC-3** sin horario de verano) y el servicio destino (`wsfe`, `wsfe_v2` o `ws_sr_constancia_inscripcion`).
2.  **Firma PKCS#7 (CMS):**
    `afip/clients/wsaa_client.py::firmar_xml_cms` invoca el binario del sistema `openssl cms -sign -nodetach -nosmimecap -signer <cert.pem> -outform DER` (incluyendo el certificado firmante) y codifica la salida en Base64.
3.  **Llamada `loginCms`:**
    Se transmite el TRA firmado en Base64 mediante SOAP (`afip/clients/wsaa_client.py::construir_login_request_soap` con `escape()` vía `afip/clients/wsaa_client.py::WSAAClient.obtener_ticket_acceso`). ARCA devuelve un XML escapado dentro de `<loginCmsReturn>` con `<token>`, `<sign>` y `<expirationTime>`.
4.  **Caché en Base de Datos y Pre-Warming:**
    El ticket se almacena en la tabla `afip_wsaatoken` (`WSAAToken`, separado por `(cuit, servicio, ambiente)`). `afip/models.py::WSAAToken.obtener_token_vigente` reutiliza el token mientras le queden más de **5 minutos** de vida (`afip/models.py::WSAAToken.esta_vigente`). En paralelo, la tarea Celery Beat `afip/tasks.py::renovar_tokens_expirados` (cada **30 minutos**, cola `afip`) renueva proactivamente tokens cuyo vencimiento esté a **2 horas o menos**.

---

## 📡 Protocolo SOAP Nativo (`ElementTree` + `requests`) y `AFIPTLSAdapter`

El ERP consume los servicios SOAP de ARCA sin dependencias pesadas (como Zeep), usando `xml.etree.ElementTree`, `xml.sax.saxutils.escape` y `requests` sobre sesiones creadas por `afip/clients/ssl_adapter.py::crear_session_afip`:

*   **Compatibilidad TLS (`afip/clients/ssl_adapter.py::AFIPTLSAdapter`):** Subclase de HTTPAdapter que configura `ctx.set_ciphers('DEFAULT:@SECLEVEL=1')` porque los servidores de ARCA/AFIP negocian llaves Diffie-Hellman de 1024 bits (rechazadas por `SECLEVEL=2` en OpenSSL 3.0+). El adaptador se monta **únicamente** en los 6 hosts `*.afip.gov.ar` (homologación y producción) manteniendo `verify=True`.
*   **WSDLs Estáticos de Referencia:** El repositorio empaqueta los esquemas locales [wsdl.xml](../wsdl.xml) y [wsdl_padron.xml](../wsdl_padron.xml) como referencia estática offline (evitando descargas remotas); los clientes SOAP (`wsaa_client.py`, `wsfev1_client.py`, `ws_padron_client.py`) construyen y parsean los envelopes XML directamente sin leer estos archivos `.xml` en tiempo de ejecución.
*   **Estructura del SOAP Envelope (WSFEv1):**
    Todas las peticiones a WSFEv1 incluyen el bloque de autorización:
    ```xml
    <ar:Auth>
        <ar:Token>string_token_wsaa</ar:Token>
        <ar:Sign>string_sign_wsaa</ar:Sign>
        <ar:Cuit>cuit_emisor</ar:Cuit>
    </ar:Auth>
    ```

---

## 🌐 Endpoints Oficiales ARCA y Despliegue en Producción

| Servicio | Homologación | Producción |
|---|---|---|
| **WSAA (`LoginCms`)** | `https://wsaahomo.afip.gov.ar/ws/services/LoginCms` | `https://wsaa.afip.gov.ar/ws/services/LoginCms` |
| **WSFEv1 (`service.asmx`)** | `https://wswhomo.afip.gov.ar/wsfev1/service.asmx` | `https://servicios1.afip.gov.ar/wsfev1/service.asmx` |
| **Padrón A5 (`getPersona_v2`)** | `https://awshomo.afip.gov.ar/sr-padron/webservices/personaServiceA5` | `https://aws.afip.gov.ar/sr-padron/webservices/personaServiceA5` |

*   **Topología de Certificados en Producción (`punto_venta=5`, vigencia `2026-05-07` a `2028-05-06`):** En el host VPS residen bajo `/var/www/erp/src/afip/certs/produccion/certificado_con_clave_produccion.pem` (`ubuntu:erp-certs`, `chmod 750` en directorios `certs/`, `homologacion/` y `produccion/`, `chmod 440` en archivos `.pem`/`.crt`/`.csr`, accesible en `:ro` para `appuser` UID `1000` + `group_add: "1002"` `erp-certs` en `erp_web`/`erp_celery_worker` y bloqueado para `www-data`/otros) y `/var/www/erp/src/afip/keys/produccion/` (`chmod 700` en directorios, `chmod 400` en claves privadas `.key`). Dentro del contenedor Docker se montan en solo lectura en `/app/afip/certs/produccion/certificado_con_clave_produccion.pem`.
*   **Verificación y Troubleshooting OpenSSL:**
    *   Vigencia del certificado: `openssl x509 -in cert.pem -noout -dates`
    *   Correspondencia certificado ↔ clave privada: comparar `openssl x509 -in cert.pem -noout -pubkey | md5sum` contra `openssl pkey -in key.pem -pubout | md5sum`.
    *   Nunca desactivar la verificación TLS (`verify=False`) en producción.

---

## 📜 Logs e Inmutabilidad (`LogARCA`)

Cada transacción SOAP relevante con la AFIP se registra en la tabla `afip_logarca` (`afip/models.py::LogARCA`, hereda directamente de `models.Model`, sin soft-delete):
*   **Tipos registrados (`TIPO_CHOICES`):** `WSAA_LOGIN`, `WSAA_ERROR`, `FE_AUTORIZAR`, `FE_ERROR` y `FE_CONSULTAR`.
*   **Inmutabilidad:** `afip/admin.py::LogARCAAdmin` bloquea creación (`has_add_permission=False`) y eliminación manual (`has_delete_permission=False`) por compliance fiscal (RG 2485/2008).
*   **Depuración:** Almacena `request_xml`, `response_xml`, `response_code`, `error` y vínculo opcional a `Comprobante` para inspeccionar respuestas SOAP crudas (incluyendo Faults HTTP 500).
