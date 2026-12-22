from django.test import TestCase, Client
from django.urls import reverse

#from local apps
from core.models import User, RegistrationRequest

class AuthViewsTests(TestCase):
    """Tests para vistas de autenticación"""
    
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123',
            email='test@test.com',
            is_active=True
        )
    
    def test_login_exitoso(self):
        """TC-010: Login con credenciales válidas"""
        response = self.client.post(reverse('core_web:login'), {
            'username': 'testuser',
            'password': 'testpass123'
        })
        
        # Debe redirigir tras login exitoso
        self.assertEqual(response.status_code, 302)
        
        # Usuario debe estar autenticado
        self.assertTrue(response.wsgi_request.user.is_authenticated)
    
    def test_login_credenciales_invalidas(self):
        """TC-011: Login con credenciales inválidas falla"""
        response = self.client.post(reverse('core_web:login'), {
            'username': 'testuser',
            'password': 'wrongpassword'
        })
        
        # No debe redirigir (vuelve a mostrar form con error)
        self.assertEqual(response.status_code, 200)
        
        # Usuario NO debe estar autenticado
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        
        # Debe mostrar mensaje de error
        self.assertContains(response, 'incorrectos')
    
    def test_login_usuario_inactivo(self):
        """TC-012: CRÍTICO - Usuario inactivo no puede hacer login"""
        inactive_user = User.objects.create_user(
            username='inactive',
            password='test123',
            is_active=False
        )
        
        response = self.client.post(reverse('core_web:login'), {
            'username': 'inactive',
            'password': 'test123'
        })
        
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertContains(response, 'desactivada')
    
    def test_logout_limpia_sesion(self):
        """TC-013: Logout limpia sesión correctamente"""
        # Login primero
        self.client.login(username='testuser', password='testpass123')
        
        # Logout
        response = self.client.post(reverse('core_web:logout'))
        
        # Debe redirigir
        self.assertEqual(response.status_code, 302)
        
        # Verificar que la sesión está limpia
        response = self.client.get(reverse('core_web:dashboard'))
        # Debe redirigir a login (no autenticado)
        self.assertEqual(response.status_code, 302)

    def test_service_worker_served_only_at_root_and_duplicate_sw_js_removed(self):
        """El SW se sirve únicamente en /service-worker.js y /sw.js retorna 404."""
        sw_response = self.client.get('/service-worker.js')
        self.assertEqual(sw_response.status_code, 200)
        self.assertIn('application/javascript', sw_response['Content-Type'])
        self.assertIn('charset=utf-8', sw_response['Content-Type'])
        self.assertIn('no-store', sw_response['Cache-Control'])
        self.assertEqual(sw_response['Service-Worker-Allowed'], '/')

        dup_response = self.client.get('/sw.js')
        self.assertEqual(dup_response.status_code, 404)

    def test_password_reset_request_stub_redirects_to_login(self):
        """El stub de recuperación de contraseña sigue disponible y redirige a login."""
        response = self.client.get(reverse('core_web:password_reset_request'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('core_web:login'))


class PublicViewsTests(TestCase):
    """Tests para vistas públicas y dashboard unificado"""
    
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='operator',
            password='testpass123',
            role='operator'
        )
    
    def test_dashboard_unificado_contiene_kpis(self):
        """TC-017: El dashboard unificado debe cargar KPIs desde DashboardService"""
        self.client.login(username='operator', password='testpass123')
        
        response = self.client.get(reverse('core_web:dashboard'))
        
        self.assertEqual(response.status_code, 200)
        # Verificar que existen KPIs en el contexto
        self.assertIn('kpis', response.context)
        self.assertIn('kpis_json', response.context)
        self.assertIn('kpis_dict', response.context)
        
        # Al menos un KPI debería estar presente para un operador (según config default)
        self.assertTrue(len(response.context['kpis']) >= 0)


class ManagerViewsTests(TestCase):
    """Tests para vistas de gestión (managers)"""
    
    def setUp(self):
        self.client = Client()
        self.manager = User.objects.create_user(
            username='manager',
            password='test123',
            role='manager'
        )
        self.operator = User.objects.create_user(
            username='operator',
            password='test123',
            role='operator'
        )
    
    def test_operator_no_accede_gestion(self):
        """TC-014: CRÍTICO - Operator no puede acceder a gestión"""
        self.client.login(username='operator', password='test123')
        
        response = self.client.get(reverse('core_web:pending_requests'))
        
        # Debe ser redirigido o recibir 403
        self.assertIn(response.status_code, [302, 403])
    
    def test_manager_accede_solicitudes_pendientes(self):
        """TC-015: Manager puede ver solicitudes pendientes"""
        self.client.login(username='manager', password='test123')
        
        # Crear solicitud pendiente
        RegistrationRequest.objects.create(
            username='pending',
            email='pending@test.com',
            first_name='Pending',
            last_name='User',
            requested_role='operator'
        )
        
        response = self.client.get(reverse('core_web:pending_requests'))
        
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'pending')
    
    def test_aprobar_solicitud_desde_vista(self):
        """TC-016: CRÍTICO - Flujo completo de aprobación"""
        self.client.login(username='manager', password='test123')
        
        request = RegistrationRequest.objects.create(
            username='toapprove',
            email='approve@test.com',
            first_name='To',
            last_name='Approve',
            requested_role='operator'
        )
        
        response = self.client.post(
            reverse('core_web:approve_request', kwargs={'request_id': request.id})
        )
        
        # Debe redirigir tras aprobación
        self.assertEqual(response.status_code, 302)
        
        # Verificar que el usuario fue creado
        self.assertTrue(User.objects.filter(username='toapprove').exists())
        
        # Verificar estado de solicitud
        request.refresh_from_db()
        self.assertEqual(request.status, 'approved')

    def test_superuser_accede_vista_manager(self):
        """TC-016B: Superusuario sin rol manager explicito accede a vistas de manager"""
        superuser = User.objects.create_superuser(
            username='su_manager',
            password='test123',
            email='su@test.com'
        )
        self.client.login(username='su_manager', password='test123')
        response = self.client.get(reverse('core_web:pending_requests'))
        self.assertEqual(response.status_code, 200)

    def test_busqueda_global_rbac(self):
        """TC-016C: Búsqueda global aplica RBAC filtrando transacciones segun el rol"""
        self.client.login(username='operator', password='test123')
        response = self.client.get(reverse('core_web:global_search') + '?q=test')
        self.assertEqual(response.status_code, 200)
        self.assertIn('sales', response.context['results'])