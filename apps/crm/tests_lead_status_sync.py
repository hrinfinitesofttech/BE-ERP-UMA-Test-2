from django.test import TestCase
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from apps.core.models import AuditLog
from apps.crm.models import Lead, Enquiry, Quotation, CustomerPO, SalesOrder
from apps.projects.models import ProjectJobMaster


class LeadStatusSyncTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username='lead_sync_tester', password='Test@12345')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.lead = Lead.objects.create(
            id='LEAD-9001',
            lead_no='LEAD-9001',
            company_name='Sync Test Engineering',
            contact_person='Raj Patel',
            mobile='9876543210',
            address='Vadodara, Gujarat',
            status='new',
        )

    def test_full_crm_to_project_lifecycle_and_manual_update(self):
        # 1. Manual status change via PATCH persists + logs AuditLog
        r = self.client.patch('/api/leads/LEAD-9001/', {'status': 'connected'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'connected')
        self.assertTrue(
            AuditLog.objects.filter(record_id='LEAD-9001', action='STATUS_CHANGE', new_value='connected').exists()
        )

        # 2. Enquiry created -> enquiry_created
        enq = Enquiry.objects.create(
            id='ENQ-TEST-1',
            enquiry_no='ENQ-TEST-1',
            lead_id=self.lead.id,
            customer_name=self.lead.company_name,
            enquiry_date='2027-01-02',
            requirement='SS Reactor',
            machine_product='SS Reactor',
            status='new',
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'enquiry_created')

        # 3. Draft quotation created -> quotation_generated (NOT quotation_sent!)
        quo = Quotation.objects.create(
            id='QT-TEST-1',
            quotation_number='QT-TEST-1',
            date='2027-01-02',
            valid_until='2027-01-31',
            customer_id='CUST-TEST-1',
            customer_name=self.lead.company_name,
            contact_person=self.lead.contact_person,
            lead_id=self.lead.id,
            enquiry_id=enq.id,
            status='draft',
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'quotation_generated')

        # 4. Quotation sent -> quotation_sent
        quo.status = 'sent'
        quo.save(update_fields=['status'])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'quotation_sent')

        # 5. Customer PO created -> po_received
        po = CustomerPO.objects.create(
            id='CPO-TEST-1',
            po_number='PO/2027/01',
            internal_cpo_no='CPO-TEST-1',
            customer_id='CUST-TEST-1',
            customer_name=self.lead.company_name,
            quotation_id=quo.id,
            quotation_number=quo.quotation_number,
            po_date='2027-01-02',
            received_date='2027-01-02',
            delivery_date='2027-03-01',
            status='received',
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'po_received')

        # 6. Sales Order created -> order_confirmed
        so = SalesOrder.objects.create(
            id='SO-TEST-1',
            sales_order_number='SO-TEST-1',
            customer_po_id=po.id,
            customer_po_number=po.po_number,
            quotation_id=quo.id,
            quotation_number=quo.quotation_number,
            customer_id='CUST-TEST-1',
            customer_name=self.lead.company_name,
            order_date='2027-01-02',
            target_delivery_date='2027-03-01',
            status='confirmed',
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'order_confirmed')

        # 7. Project created -> project_created -> project_in_progress -> project_completed
        prj = ProjectJobMaster.objects.create(
            id='UTF-27-001',
            project_number='UTF-27-001',
            job_number='JOB-UTF-27-001',
            customer_id='CUST-TEST-1',
            customer_name=self.lead.company_name,
            sales_order_id=so.id,
            sales_order_number=so.sales_order_number,
            customer_po_number=po.po_number,
            product_name='SS Reactor',
            start_date='2027-01-02',
            target_delivery_date='2027-03-01',
            current_status='planning',
            stage='Kickoff & Planning',
            progress_percent=0,
        )
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'project_created')

        prj.current_status = 'in_progress'
        prj.stage = 'Shop Assembly'
        prj.progress_percent = 50
        prj.save(update_fields=['current_status', 'stage', 'progress_percent'])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'project_in_progress')

        prj.current_status = 'completed'
        prj.stage = 'Completed'
        prj.progress_percent = 100
        prj.save(update_fields=['current_status', 'stage', 'progress_percent'])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'project_completed')

        # 8. Updating an older enquiry never regresses a completed project lead
        enq.status = 'under_review'
        enq.save(update_fields=['status'])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'project_completed')

        # 9. Serializer returns live lifecycle metadata
        r_get = self.client.get('/api/leads/LEAD-9001/')
        self.assertEqual(r_get.status_code, 200)
        body = r_get.json()
        self.assertEqual(body['lifecycleStatus'], 'project_completed')
        self.assertEqual(body['lifecycleRef'], 'UTF-27-001')
        self.assertEqual(body['lifecycleProgress'], 100)
        self.assertEqual(body['lifecycleLink'], '/projects/UTF-27-001')

    def test_manual_rejected_not_overwritten_by_old_doc_edit(self):
        enq = Enquiry.objects.create(
            id='ENQ-TEST-2',
            enquiry_no='ENQ-TEST-2',
            lead_id=self.lead.id,
            customer_name=self.lead.company_name,
            enquiry_date='2027-01-02',
            requirement='Vessel',
            machine_product='Vessel',
            status='new',
        )
        self.client.patch('/api/leads/LEAD-9001/', {'status': 'rejected'}, format='json')
        enq.status = 'under_review'
        enq.save(update_fields=['status'])
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, 'rejected')
