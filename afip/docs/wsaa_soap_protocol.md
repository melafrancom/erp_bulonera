---
type: architecture
domain: afip
apps: [afip, bills]
status: active
updated: 2026-12-05
summary: "Protocolo de autenticación WSAA, firma PKCS#7, WSDLs estáticos locales, endpoints ARCA y bitácora inmutable LogARCA."
tags: [obsidian/architecture, domain/afip]
---

# 🔑 Autenticación WSAA y Protocolo SOAP

> **Mapa neuronal:** **Módulo:** [afip](../README.md) | **Relacionados:** [bills](../../bills/README.md) · [afip_integration](../../bills/docs/afip_integration.md) · [customers](../../customers/README.md)

Este documento detalla el mecanismo de autenticación criptográfica de **BULONERA ERP** con la AFIP, cubriendo el ciclo del WSAA (Web Service de Autenticación y Autorización) y el consumo de servicios SOAP.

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

    ERP->>ERP: Generar XML TRA (Requerimiento de Ticket)
    ERP->>ERP: Firmar TRA usando Certificado PEM (PKCS#7 / CMS)
    ERP->>WSAA: Enviar TRA firmado (SOAP loginCms)
    WSAA->>WSAA: Validar Firma y Certificado
    WSAA-->>ERP: Retorna Token + Sign (XML)
    ERP->>ERP: Cachear en WSAAToken (Válido por 12 horas)
    
    Note over ERP: Operaciones de Facturación
    ERP->>WSFE: Enviar Comprobante (Token + Sign + CUIT)
    WSFE-->>ERP: Retorna CAE (Autorizado / Rechazado)
```

1.  **Ticket de Requerimiento de Acceso (TRA):**
    Un documento XML que especifica el CUIT emisor, el servicio destino (`wsfe`, `ws_sr_constancia_inscripcion`) y una marca temporal de vigencia.
2.  **Firma PKCS#7 (CMS):**
    La librería de criptografía (OpenSSL) firma el XML utilizando la clave privada del emisor y genera una envoltura criptográfica (CMS).
3.  **Llamada `loginCms`:**
    Se transmite el TRA firmado en base64 mediante una solicitud SOAP. La AFIP responde con un XML que contiene un `Token` y un `Sign` (firma de la AFIP).
4.  **Caché en Base de Datos:**
    El token se almacena en la tabla `afip_wsaatoken`. Cada llamada a facturación invoca `WSAAToken.obtener_token_vigente()`, evitando renegociar con la AFIP si el token actual sigue vigente (expira a las 12 horas; se renueva si le quedan menos de 5 minutos de vida).

---

## 📡 Protocolo SOAP nativo (`ElementTree` + `requests`)

El ERP consume los servicios SOAP de ARCA sin dependencias pesadas (como Zeep), usando `xml.etree.ElementTree`, `requests` y el adaptador TLS 1.2 `crear_session_afip` (`afip/clients/ssl_adapter.py`) en `wsaa_client.py`, `wsfev1_client.py` y `ws_padron_client.py`:

*   **WSDLs Locales de Referencia:** Para evitar latencia y fallos al descargar definiciones en caliente, el repositorio empaqueta los esquemas estáticos ([wsdl.xml](../wsdl.xml) y [wsdl_padron.xml](../wsdl_padron.xml)).
*   **Estructura del SOAP Envelope:**
    Todas las peticiones a la API del Web Service de Facturación (WSFEv1) envían como cabecera un objeto de autorización:
    ```xml
    <FEAuthRequest>
        <Token>string_token_wsaa</Token>
        <Sign>string_sign_wsaa</Sign>
        <Cuit>cuit_emisor</Cuit>
    </FEAuthRequest>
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

Cada transacción SOAP física con la AFIP se registra en la tabla `afip_logarca`.
*   **Inmutabilidad:** No admite borrado lógico. Las filas se insertan directamente de forma física y no se editan.
*   **Depuración:** Guarda el request XML original y la respuesta XML de AFIP. Si ocurre un fallo en los servidores de AFIP, se puede inspeccionar la respuesta exacta devuelta por el servidor (incluyendo errores SOAP de nivel HTTP 500).
