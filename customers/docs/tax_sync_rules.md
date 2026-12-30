---
type: architecture
domain: customers
apps: [customers, afip]
status: active
updated: 2026-12-02
summary: "Validación de checksum CUIT/CUIL y reglas de protección del IVA al sincronizar clientes con Padrón AFIP."
tags: [obsidian/architecture, domain/customers]
---

# ⚖️ Sincronización Fiscal de Clientes y Protección del IVA

> **Mapa neuronal:** **Módulo:** [customers](../README.md) | **Relacionados:** [afip](../../afip/README.md) · [wsaa_soap_protocol](../../afip/docs/wsaa_soap_protocol.md) · [bills](../../bills/README.md)

Este documento detalla el algoritmo de validación de CUITs y la lógica de protección del IVA aplicada al sincronizar los datos de clientes contra el padrón impositivo de la AFIP en **BULONERA ERP**.

---

## 🔢 Validación de CUIT/CUIL (Checksum Modulus 11)

Antes de guardar o sincronizar cualquier cliente, el sistema valida la estructura del CUIT/CUIL/DNI mediante el validador [validate_cuit_checksum](../models.py#L53-L58):

1.  **Formatos Admitidos:** Se admiten números sin guiones, con longitud entre 7 y 11 dígitos.
2.  **Dígito Verificador (Modulus 11):** Para identificadores de 11 dígitos, se ejecuta el cálculo de checksum oficial de la AFIP:
    *   Se multiplican los primeros 10 dígitos por los factores de ponderación correspondientes: `[5, 4, 3, 2, 7, 6, 5, 4, 3, 2]`.
    *   Se calcula la suma de los productos.
    *   El resto de la división por 11 determina el dígito verificador. Si el cálculo no coincide con el último dígito ingresado, el registro es rechazado con un error de validación (`ValidationError`).

---

## 🛡️ Regla de Protección Impositiva en la Sincronización

La sincronización de la condición de IVA se realiza mediante el servicio `sincronizar_condicion_iva(customer)`.
Debido a inconsistencias comunes en los padrones impositivos o restricciones temporales en las consultas automáticas de la AFIP, se ha diseñado una regla de protección del IVA para evitar degradaciones involuntarias de cuentas de clientes:

### El Flujo de Decisión:

```mermaid
flowchart TD
    Start[Sincronizar IVA] --> CheckCUIT{¿CUIT es válido de 11 dígitos?}
    CheckCUIT -->|No| Skip[Ignorar consulta]
    CheckCUIT -->|Sí| AFIP[Delegar en afip.services.padron_service.consultar_padron_afip]
    
    AFIP -->|Fallo Red / Error| EndLog[Registrar Error en Log]
    AFIP -->|Éxito: Retorna Condición| CheckCF{¿Condición es 'CF' Consumidor Final?}
    
    CheckCF -->|No: RI, MONO, EX| Update[Actualizar tax_condition en local]
    CheckCF -->|Sí| CheckLocal{¿Local es RI, MONO o EX?}
    
    CheckLocal -->|Sí| Protect[⚠️ REGULA DE PROTECCIÓN: Preservar Local, no degradar a CF]
    CheckLocal -->|No| UpdateCF[Actualizar a CF]
```

### Justificación de la Regla:
Cuando el padrón de AFIP no tiene registros impositivos actualizados de un CUIT (o devuelve un error de persona no registrada), suele reportar por defecto la condición de **Consumidor Final (CF)**. 
Si el cliente es una empresa y localmente ya está configurado como **Responsable Inscripto (RI)** (lo cual fue validado por su documentación física de IVA), sobreescribir este dato con `'CF'` causaría que el sistema emita Facturas B en lugar de Facturas A, generando un problema fiscal grave.

Por lo tanto, el sistema **nunca** sobrescribe con `'CF'` a un cliente que localmente ya posee una condición de IVA más específica (`'RI'`, `'MONO'`, `'EX'`).

Además, la actualización automática limpia temporalmente `customer.updated_by` alrededor de `save(update_fields=['tax_condition'])` (restaurándolo en `finally`) para que la señal `customer_pre_save` registre el `AuditLog` como cambio de sistema (`user=None`) sin sobrescribir la columna `updated_by` en BD ni mutar el objeto en memoria. Los logs de `customers.services` identifican al cliente únicamente por `customer_id`.
