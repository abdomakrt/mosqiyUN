# -*- coding: utf-8 -*-
"""
اختبارات التحقق من الملاحظات الست الجديدة في نظام موزّع الجمعة
"""
import random
import unittest
from datetime import date, timedelta

from app import app, get_friday_selection_context
from models import db, Mosque, Khateb, Assignment, WeeklySchedule, AppSetting
from engine import DistributionEngine


class TestRequestedFeatures(unittest.TestCase):

    def setUp(self):
        app.config['TESTING'] = True
        app.config['WTF_CSRF_ENABLED'] = False
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()
        self.client = app.test_client()
        self.engine = DistributionEngine()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def login_as_admin(self):
        with self.client.session_transaction() as sess:
            sess['user_id'] = 'admin'
            sess['role'] = 'admin'
            sess['name'] = 'مدير النظام'

    def login_as_khateb(self, khateb):
        with self.client.session_transaction() as sess:
            sess['user_id'] = khateb.id
            sess['role'] = 'khateb'
            sess['khateb_id'] = khateb.id
            sess['name'] = khateb.name

    def create_mosques_and_khatebs(self, num_mosques=4, num_khatebs=4):
        mosques = []
        for i in range(num_mosques):
            m = Mosque(name=f"جامع الاختبار {i+1}", address=f"حي {i+1}")
            db.session.add(m)
            mosques.append(m)

        khatebs = []
        names = [
            "الشيخ أحمد علي",
            "الشيخ عبد الله سعد",
            "الشيخ محمد حسن",
            "الشيخ عمر خالد",
            "الشيخ إبراهيم يوسف",
            "الشيخ فهد صالح",
        ]
        for i in range(num_khatebs):
            k = Khateb(
                name=names[i % len(names)],
                phone=f"050000010{i+1}",
                is_active=1,
                availability_mode='always',
                current_cycle=1
            )
            k.set_password('123456')
            db.session.add(k)
            khatebs.append(k)

        db.session.commit()
        return mosques, khatebs

    # 1. رؤية جميع التوزيعات الأقدم والأحدث مع أزرار الفلترة
    def test_multiple_distributions_visible_and_filterable(self):
        self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=3)
        self.login_as_admin()

        friday_1 = self.engine.get_current_friday()
        friday_2 = friday_1 + timedelta(days=7)
        past_friday = friday_1 - timedelta(days=14)

        self.engine.distribute_for_week(past_friday)
        self.engine.distribute_for_week(friday_1)
        self.engine.distribute_for_week(friday_2)

        # عند عرض الأسبوع الثاني، يجب أن يظل الأسبوع الأول والأقدم ظاهرين في سجل التوزيعات والفلتر
        resp = self.client.get(f'/distribution?date={friday_2.strftime("%Y-%m-%d")}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn(friday_1.strftime('%Y-%m-%d'), html)
        self.assertIn(friday_2.strftime('%Y-%m-%d'), html)
        self.assertIn(past_friday.strftime('%Y-%m-%d'), html)
        self.assertIn('scheduleFilterGroup', html)
        self.assertIn('القادمة (2)', html)
        self.assertIn('السابقة (1)', html)

        # الانتقال إلى التوزيعة الأقدم
        resp_old = self.client.get(f'/distribution?date={friday_1.strftime("%Y-%m-%d")}')
        self.assertEqual(resp_old.status_code, 200)
        self.assertIn(f'جدول توزيع جمعة: <span class="text-success">{friday_1.strftime("%Y-%m-%d")}</span>', resp_old.get_data(as_text=True))

    # 2. منع الأرقام في حقل الاسم ومنع الحروف في حقل الجوال
    def test_name_and_phone_validation(self):
        self.login_as_admin()

        # رقم في حقل الاسم -> مرفوض
        resp = self.client.post('/khateb/add', data={
            'name': '0501234567',
            'phone': '0501112223',
            'password': '123456',
            'availability_mode': 'always'
        }, follow_redirects=True)
        self.assertIn('لا يمكن إدخال أرقام في حقل اسم الخطيب', resp.get_data(as_text=True))
        self.assertEqual(Khateb.query.count(), 0)

        # اسم به أرقام -> مرفوض
        resp2 = self.client.post('/khateb/add', data={
            'name': 'الشيخ أحمد 123',
            'phone': '0501112223',
            'password': '123456',
            'availability_mode': 'always'
        }, follow_redirects=True)
        self.assertIn('لا يمكن إدخال أرقام في حقل اسم الخطيب', resp2.get_data(as_text=True))
        self.assertEqual(Khateb.query.count(), 0)

        # حروف في حقل الجوال -> مرفوض
        resp3 = self.client.post('/khateb/add', data={
            'name': 'الشيخ محمد علي',
            'phone': 'محمد علي',
            'password': '123456',
            'availability_mode': 'always'
        }, follow_redirects=True)
        self.assertIn('رقم الجوال غير صحيح', resp3.get_data(as_text=True))
        self.assertEqual(Khateb.query.count(), 0)

        # تجربة نفس التحقق في صفحة التسجيل الذاتي
        resp4 = self.client.post('/register', data={
            'name': '12345678',
            'phone': 'أحمد',
            'password': 'secret'
        }, follow_redirects=True)
        self.assertIn('لا يمكن إدخال أرقام في حقل اسم الخطيب', resp4.get_data(as_text=True))
        self.assertEqual(Khateb.query.count(), 0)

        # بيانات صحيحة (مع أرقام عربية في الجوال) -> مقبول ويُطبَّع الجوال
        resp5 = self.client.post('/khateb/add', data={
            'name': 'الشيخ خالد بن وليد',
            'phone': '٠٥٠٩٩٩٨٨٨٧',
            'password': '123456',
            'availability_mode': 'always'
        }, follow_redirects=True)
        self.assertEqual(Khateb.query.count(), 1)
        k = Khateb.query.first()
        self.assertEqual(k.phone, '0509998887')

    # 3. تحديد أسبوع بداية التناوب (الجمعة القادمة أم بعد القادمة)
    def test_alternate_week_start_next_vs_after_next(self):
        self.login_as_admin()
        ctx = get_friday_selection_context()
        next_fri = ctx['next_friday']
        after_next_fri = ctx['after_next_friday']
        third_fri = after_next_fri + timedelta(days=7)

        # خطيب يبدأ من الجمعة القادمة
        self.client.post('/khateb/add', data={
            'name': 'الشيخ الأول للتناوب',
            'phone': '0501010101',
            'password': '123456',
            'availability_mode': 'alternate',
            'alternate_offset': str(ctx['offset_next'])
        })
        # خطيب يبدأ من الجمعة بعد القادمة
        self.client.post('/khateb/add', data={
            'name': 'الشيخ الثاني للتناوب',
            'phone': '0502020202',
            'password': '123456',
            'availability_mode': 'alternate',
            'alternate_offset': str(ctx['offset_after_next'])
        })

        k1 = Khateb.query.filter_by(phone='0501010101').first()
        k2 = Khateb.query.filter_by(phone='0502020202').first()

        self.assertTrue(k1.is_available_for_date(next_fri))
        self.assertFalse(k1.is_available_for_date(after_next_fri))
        self.assertTrue(k1.is_available_for_date(third_fri))

        self.assertFalse(k2.is_available_for_date(next_fri))
        self.assertTrue(k2.is_available_for_date(after_next_fri))
        self.assertFalse(k2.is_available_for_date(third_fri))

    # 4 & 5. توحيد واجهة الإضافة والتعديل + اختيار أسابيع عدم الإتاحة بالاختيار
    def test_unified_modal_and_selectable_unavailable_fridays(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=1)
        self.login_as_admin()
        ctx = get_friday_selection_context()
        f1 = ctx['upcoming_fridays'][0]['date_str']
        f3 = ctx['upcoming_fridays'][2]['date_str']

        # واجهة الخطباء تحتوي على المودال الموحد ومربعات اختيار الجمعات
        page = self.client.get('/khutbas')
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn('id="khatebModal"', html)
        self.assertIn('id="khatebUnifiedForm"', html)
        self.assertNotIn('addKhatebModal', html)
        self.assertIn('class="form-check-input unavailable-date-cb"', html)
        self.assertIn(f'value="{f1}"', html)

        # تعديل الخطيب عبر نفس الحقول الموحدة
        k = khatebs[0]
        resp = self.client.post(f'/khateb/{k.id}/edit', data={
            'name': 'الشيخ أحمد المعدل',
            'phone': k.phone,
            'password': 'newpass99',
            'availability_mode': 'alternate',
            'alternate_offset': str(ctx['offset_after_next']),
            'unavailable_dates': [f1, f3],
            'forbidden_mosques': [str(mosques[0].id)],
            'initial_visited_mosques': [str(mosques[1].id)]
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        updated = db.session.get(Khateb, k.id)
        self.assertEqual(updated.name, 'الشيخ أحمد المعدل')
        self.assertTrue(updated.check_password('newpass99'))
        self.assertEqual(updated.get_unavailable_dates(), sorted([f1, f3]))
        self.assertEqual(updated.get_forbidden_mosques(), [mosques[0].id])
        self.assertEqual(updated.get_initial_visited_mosques(), [mosques[1].id])

    # 6. تحديد المساجد التي زارها الخطيب مسبقاً لتُحسب من الدورة الأولى (للخطيب والمدير)
    def test_initial_visited_mosques_count_in_cycle_1_only(self):
        mosques, _ = self.create_mosques_and_khatebs(num_mosques=4, num_khatebs=0)

        # 1) تسجيل خطيب جديد يحدد أنه زار مسجد 1 ومسجد 2 مسبقاً
        resp = self.client.post('/register', data={
            'name': 'الشيخ سليم المسجل',
            'phone': '0505556667',
            'password': 'password1',
            'availability_mode': 'always',
            'initial_visited_mosques': [str(mosques[0].id), str(mosques[1].id)]
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        k = Khateb.query.filter_by(phone='0505556667').first()
        self.assertIsNotNone(k)
        k.is_active = 1
        db.session.commit()

        # التحقق من احتسابها في الدورة الأولى فقط
        self.assertEqual(k.get_visited_mosques_in_cycle(cycle=1), sorted([mosques[0].id, mosques[1].id]))
        self.assertEqual(k.get_visited_mosques_in_cycle(cycle=2), [])

        # التحقق من بوابة الخطيب (/my) تظهر 2 من أصل 4 (50%)
        self.login_as_khateb(k)
        portal_html = self.client.get('/my').get_data(as_text=True)
        self.assertIn('أنجزت خطبة في 2 مسجداً من أصل 4 مسموحة', portal_html)

        # التوزيع لأسبوعين: يجب أن يذهب فقط لمسجد 3 ومسجد 4 في الدورة 1!
        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)
        f3 = f2 + timedelta(days=7)

        ok1, _, a1, _ = self.engine.distribute_for_week(f1)
        self.assertTrue(ok1)
        self.assertIn(a1[0].mosque_id, [mosques[2].id, mosques[3].id])
        self.assertEqual(a1[0].cycle_number, 1)

        ok2, _, a2, _ = self.engine.distribute_for_week(f2)
        self.assertTrue(ok2)
        self.assertIn(a2[0].mosque_id, [mosques[2].id, mosques[3].id])
        self.assertNotEqual(a2[0].mosque_id, a1[0].mosque_id)
        self.assertEqual(a2[0].cycle_number, 1)

        # الأسبوع الثالث: أتم الدورة الأولى (2 مسبقاً + 2 بالتوزيع = 4)، ينتقل تلقائياً للدورة 2 وتُتاح له كل المساجد الأربعة
        ok3, _, a3, _ = self.engine.distribute_for_week(f3)
        self.assertTrue(ok3)
        self.assertEqual(a3[0].cycle_number, 2)

        # التحقق من قدرة الخطيب على تعديل المساجد المزارة مسبقاً من ملفه (/my/profile)
        self.login_as_khateb(k)
        prof_resp = self.client.post('/my/profile', data={
            'availability_mode': 'always',
            'initial_visited_mosques': [str(mosques[0].id)]
        }, follow_redirects=True)
        self.assertEqual(prof_resp.status_code, 200)
        self.assertEqual(db.session.get(Khateb, k.id).get_initial_visited_mosques(), [mosques[0].id])

    # 7. إعادة بناء جدول الأسبوع تلقائياً عند اعتذار خطيبين وبقاء احتياط خطب مسبقاً في المسجد المطلوب
    def test_apology_triggers_automatic_week_rebuild_for_remaining_reserve(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=6)
        target_friday = date(2026, 12, 11)

        # الخطيب السادس (عبد الستار) معتذر مسبقاً في 2026-12-11
        abdulsattar = khatebs[5]
        abdulsattar.name = 'الشيخ عبد الستار'
        abdulsattar.set_unavailable_dates(['2026-12-11'])

        # الخطيب الخامس (الاحتياط الأخير) زار المسجد 1 والمسجد 2 مسبقاً، فلا يصلح له إلا المسجد 3
        reserve_last = khatebs[4]
        reserve_last.set_initial_visited_mosques([mosques[0].id, mosques[1].id])
        db.session.commit()

        ok, msg, assignments, reserves = self.engine.distribute_for_week(target_friday)
        self.assertTrue(ok)
        self.assertEqual(len(assignments), 3)
        self.assertEqual(len(reserves), 2)
        self.assertIn(reserve_last.id, [r.id for r in reserves])
        self.assertNotIn(abdulsattar.id, [a.khateb_id for a in assignments])
        self.assertNotIn(abdulsattar.id, [r.id for r in reserves])

        # اعتذار خطيب المسجد 1 -> يتم تعويضه مباشرة بالاحتياط الأول
        assign_m1 = Assignment.query.filter_by(
            week_date=target_friday, mosque_id=mosques[0].id, status='confirmed'
        ).first()
        ok_ap1, _, rep1 = self.engine.apologize_and_reassign(assign_m1.id)
        self.assertTrue(ok_ap1)
        self.assertIsNotNone(rep1)

        # اعتذار خطيب المسجد 2 -> المتبقي في الاحتياط (reserve_last) خطب في المسجد 2 مسبقاً!
        # يجب إعادة بناء جدول الأسبوع تلقائياً وتوزيع reserve_last في المسجد 3 ونقل خطيب المسجد 3 إلى المسجد 2
        assign_m2 = Assignment.query.filter_by(
            week_date=target_friday, mosque_id=mosques[1].id, status='confirmed'
        ).first()
        ok_ap2, msg_ap2, rep2 = self.engine.apologize_and_reassign(assign_m2.id)
        self.assertTrue(ok_ap2)
        self.assertIsNotNone(rep2, f"يجب تعيين بديل بعد إعادة بناء الجدول: {msg_ap2}")

        confirmed_after = Assignment.query.filter_by(
            week_date=target_friday, status='confirmed'
        ).all()
        self.assertEqual(len(confirmed_after), 3, "يجب تغطية المساجد الثلاثة جميعها بعد إعادة البناء")
        confirmed_khateb_ids = {a.khateb_id for a in confirmed_after}
        self.assertIn(reserve_last.id, confirmed_khateb_ids, "يجب توزيع الاحتياط المتبقي")
        self.assertNotIn(abdulsattar.id, confirmed_khateb_ids, "يجب استبعاد المعتذر مسبقاً (عبد الستار)")
        self.assertNotIn(assign_m1.khateb_id, confirmed_khateb_ids, "يجب استبعاد المعتذر الأول")
        self.assertNotIn(assign_m2.khateb_id, confirmed_khateb_ids, "يجب استبعاد المعتذر الثاني")

        # التأكد من ذهاب reserve_last للمسجد 3 تحديداً (المسجد الوحيد غير المزار له)
        reserve_assign = Assignment.query.filter_by(
            week_date=target_friday, khateb_id=reserve_last.id, status='confirmed'
        ).first()
        self.assertEqual(reserve_assign.mosque_id, mosques[2].id)

        # التأكد من تحديث قائمة الاحتياط لتصبح فارغة (0)
        sched = WeeklySchedule.query.filter_by(week_date=target_friday).first()
        self.assertEqual(sched.get_reserve_khateb_ids(), [])

    # 8. تصفير النظام كله من الإعدادات ومسح أي توزيعة (في المستقبل أو الماضي)
    def test_reset_entire_system_and_delete_any_distribution(self):
        self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=4)
        self.login_as_admin()
        AppSetting.set('admin_password_hash', 'test-hash-keep')

        future_friday = self.engine.get_current_friday() + timedelta(days=7)
        past_friday = self.engine.get_current_friday() - timedelta(days=14)
        self.engine.distribute_for_week(future_friday)
        self.engine.distribute_for_week(past_friday)

        # التحقق من ظهور أزرار إزالة سجل العرض للماضي مع إخفاء التوزيع الآلي وصفحة الإعدادات المحدثة
        dist_html = self.client.get(f'/distribution?date={past_friday.strftime("%Y-%m-%d")}').get_data(as_text=True)
        self.assertIn('/distribution/delete', dist_html)
        self.assertIn('إزالة من سجل العرض', dist_html)
        self.assertNotIn('/distribution/create', dist_html)

        settings_html = self.client.get('/settings').get_data(as_text=True)
        self.assertIn('تصفير النظام كله', settings_html)
        self.assertNotIn('/settings/reset/cycles', settings_html)

        # مسح التوزيعة الماضية أثناء الوقوف على التوزيعة المستقبلية: يُحذف سجل العرض وتبقى التعيينات السابقة
        del_resp = self.client.post('/distribution/delete', data={
            'target_date': past_friday.strftime('%Y-%m-%d'),
            'redirect_date': future_friday.strftime('%Y-%m-%d')
        }, follow_redirects=False)
        self.assertEqual(del_resp.status_code, 302)
        self.assertIn(future_friday.strftime('%Y-%m-%d'), del_resp.location)
        self.assertEqual(Assignment.query.filter_by(week_date=past_friday).count(), 3)
        self.assertIsNone(WeeklySchedule.query.filter_by(week_date=past_friday).first())
        self.assertEqual(Assignment.query.filter_by(week_date=future_friday).count(), 3)

        # مسح التوزيعة الحالية (المستقبلية)
        self.client.post('/distribution/delete', data={
            'target_date': future_friday.strftime('%Y-%m-%d')
        }, follow_redirects=True)
        self.assertEqual(Assignment.query.filter_by(week_date=future_friday).count(), 0)
        self.assertIsNone(WeeklySchedule.query.filter_by(week_date=future_friday).first())

        # إعادة توزيع ثم تصفير النظام كله
        self.engine.distribute_for_week(future_friday)
        reset_resp = self.client.post('/settings/reset/all', follow_redirects=True)
        self.assertEqual(reset_resp.status_code, 200)
        self.assertEqual(Mosque.query.count(), 0)
        self.assertEqual(Khateb.query.count(), 0)
        self.assertEqual(Assignment.query.count(), 0)
        self.assertEqual(WeeklySchedule.query.count(), 0)
        # بقاء إعداد كلمة مرور المدير سليماً
        self.assertEqual(AppSetting.get('admin_password_hash'), 'test-hash-keep')

    # 9. عرض جميع التوزيعات والجدول الكامل للجمعة القادمة ونقل زر التفضيلات للأعلى في بوابة الخطيب
    def test_khateeb_portal_shows_all_distributions_full_mosques_and_top_preferences_btn(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=4)
        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)
        past_f = f1 - timedelta(days=7)

        self.engine.distribute_for_week(past_f)
        self.engine.distribute_for_week(f1)
        self.engine.distribute_for_week(f2)

        k = khatebs[0]
        self.login_as_khateb(k)

        resp = self.client.get('/my')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # زر تعديل التفضيلات موجود في الأعلى قبل بطاقة تكليفك ولونه واضح (btn-warning)
        pref_pos = html.find('تعديل التفضيلات والإعدادات')
        upcoming_pos = html.find('تكليفك للجمعة القادمة')
        self.assertGreater(pref_pos, -1)
        self.assertGreater(upcoming_pos, pref_pos)
        self.assertIn('btn-warning', html)

        # عرض أقرب جمعة قادمة (f1) كجدول كامل لجميع المساجد
        self.assertIn(f'جدول التوزيع الكامل لجميع المساجد:\n                            <span class="text-success">{f1.strftime("%Y-%m-%d")}</span>', html)
        for m in mosques:
            self.assertIn(m.name, html)

        # ظهور جميع التوزيعات المنشأة (القادمة والسابقة) وإمكانية التبديل إلى f2
        self.assertIn(f1.strftime('%Y-%m-%d'), html)
        self.assertIn(f2.strftime('%Y-%m-%d'), html)
        self.assertIn(past_f.strftime('%Y-%m-%d'), html)

        resp_f2 = self.client.get(f'/my?week={f2.strftime("%Y-%m-%d")}')
        self.assertEqual(resp_f2.status_code, 200)
        html_f2 = resp_f2.get_data(as_text=True)
        self.assertIn(f'<span class="text-success">{f2.strftime("%Y-%m-%d")}</span>', html_f2)
        for m in mosques:
            self.assertIn(m.name, html_f2)

    # 10. الخطيب بالتناوب (جمعة وجمعة) يدخل في دورات الراحة كالخطيب الدائم ولا يحصل على أولوية زائفة من أسبوع التوقف
    def test_alternate_khateb_enters_rest_rotation_like_always(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=4)
        ctx = get_friday_selection_context()
        f1 = ctx['next_friday']
        f2 = f1 + timedelta(days=7)
        f3 = f2 + timedelta(days=7)

        # جعل الخطيب الرابع بنظام التناوب (متاح في f1 و f3، ومتوقف في f2)
        alt_khateb = khatebs[3]
        alt_khateb.availability_mode = 'alternate'
        alt_khateb.alternate_offset = ctx['offset_next']
        db.session.commit()

        # بدون سجل سابق: تتساوى درجة الأولوية تماماً مع الخطيب الدائم
        self.assertEqual(
            self.engine.compute_urgency(alt_khateb, f1),
            self.engine.compute_urgency(khatebs[0], f1)
        )

        # محاكاة خطبة التناوبي في f1 (مع توقفه الدوري في f2) وخطبة الدائم في f1 و f2
        db.session.add(Assignment(
            khateb_id=alt_khateb.id, mosque_id=mosques[0].id,
            week_date=f1, cycle_number=1, status='confirmed'
        ))
        db.session.add(Assignment(
            khateb_id=khatebs[0].id, mosque_id=mosques[1].id,
            week_date=f1, cycle_number=1, status='confirmed'
        ))
        db.session.add(Assignment(
            khateb_id=khatebs[0].id, mosque_id=mosques[0].id,
            week_date=f2, cycle_number=1, status='confirmed'
        ))
        db.session.add(WeeklySchedule(week_date=f1))
        db.session.add(WeeklySchedule(week_date=f2))
        db.session.commit()

        # في f3 لا يُحسب أسبوع توقف التناوبي (f2) كراحة له
        self.assertEqual(self.engine.compute_rest_stats(alt_khateb.id, f3), (1, 0))
        self.assertEqual(self.engine.get_recent_rest_count(alt_khateb.id, f3), 0)
        self.assertEqual(self.engine.get_recent_rest_count(khatebs[0].id, f3), 0)
        # لا يحصل التناوبي على أي مكافأة أولوية إضافية مقارنة بالدائم الذي خطب في آخر جمعة متاحة له
        self.assertGreaterEqual(
            self.engine.compute_urgency(alt_khateb, f3),
            self.engine.compute_urgency(khatebs[0], f3)
        )
        self.assertEqual(self.engine.compute_urgency(alt_khateb, f3), -4)

        # على مدى 16 أسبوعاً بوجود فائض خطباء (2 مساجد و4 خطباء)، يجب أن يدخل التناوبي الراحة فعلياً في جمعاته المتاحة
        Assignment.query.delete()
        WeeklySchedule.query.delete()
        db.session.commit()
        random.seed(123)
        alt_active_weeks = 0
        alt_rest_weeks = 0
        for i in range(16):
            week_d = f1 + timedelta(days=7 * i)
            ok, msg, assigns, reserves = self.engine.distribute_for_week(week_d)
            self.assertTrue(ok, msg)
            if alt_khateb.is_available_for_date(week_d):
                alt_active_weeks += 1
                if alt_khateb.id in {r.id for r in reserves}:
                    alt_rest_weeks += 1
        self.assertEqual(alt_active_weeks, 8)
        self.assertGreater(alt_rest_weeks, 0)

    # 11. الخطيب الذي اعتذر يحصل على أولوية أعلى في الجمعة التالية ثم تعود أولويته للوضع الطبيعي بعد أن يخطب
    def test_apologized_khateb_gets_higher_priority_next_week(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=4)
        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)
        f3 = f2 + timedelta(days=7)

        # توزيع الأسبوع الأول
        ok1, _, a1, reserves1 = self.engine.distribute_for_week(f1)
        self.assertTrue(ok1)

        # خطيب من المعينين يعتذر في f1، بينما يوجد احتياط أيضاً لم يخطب في f1
        apologizing_assign = a1[0]
        apologized_k = db.session.get(Khateb, apologizing_assign.khateb_id)
        reserve_k = reserves1[0]
        self.engine.apologize_and_reassign(apologizing_assign.id)

        # خطيب آخر اعتذر مسبقاً عن f1 عبر unavailable_dates
        pre_apologized_k = reserves1[1]
        pre_apologized_k.set_unavailable_dates([f1.strftime('%Y-%m-%d')])
        db.session.commit()

        # في f2: كلا المعتذرين (عن تكليف f1 أو المعتذر مسبقاً عن f1) يحصلان على درجة أعلى من الاحتياط العادي الذي ارتاح فقط
        score_apologized = self.engine.compute_urgency(apologized_k, f2)
        score_pre_apologized = self.engine.compute_urgency(pre_apologized_k, f2)
        # نختبر مقارنة مباشرة مع خطيب لم يعتذر بنفس حالة الراحة (مثلاً خطيب لم يخطب في f1 دون اعتذار)
        fresh_k = Khateb(name='الشيخ الاحتياطي المحايد', phone='0508887776', is_active=1, availability_mode='always')
        fresh_k.set_password('123456')
        db.session.add(fresh_k)
        db.session.commit()
        score_neutral_rested = self.engine.compute_urgency(fresh_k, f2)

        self.assertGreater(score_apologized, score_neutral_rested)
        self.assertGreater(score_pre_apologized, score_neutral_rested)

        # عند توزيع f2 (يوجد مسجدان فقط مقابل 5 خطباء متاحين): يجب تعيين المعتذرين الاثنين على المسجدين!
        ok2, _, a2, _ = self.engine.distribute_for_week(f2)
        self.assertTrue(ok2)
        assigned_f2 = {a.khateb_id for a in a2}
        self.assertIn(apologized_k.id, assigned_f2)
        self.assertIn(pre_apologized_k.id, assigned_f2)

        # بعد أن خطبا في f2، تزول أولوية الاعتذار في f3 وتعود للحساب الطبيعي
        self.assertFalse(self.engine.has_recent_uncompensated_apology(apologized_k, f3))
        self.assertFalse(self.engine.has_recent_uncompensated_apology(pre_apologized_k, f3))

    # 12. ترحيل قاعدة البيانات القديمة (التي تحتوي على mosques_visited وحقول الموضوع) إلى الهيكل الجديد
    def test_migrate_legacy_sqlite_file(self):
        import os
        import sqlite3
        import tempfile
        from app import migrate_legacy_sqlite_file

        fd, tmp_path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        try:
            conn = sqlite3.connect(tmp_path)
            conn.executescript("""
                CREATE TABLE mosque (
                    id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL,
                    address VARCHAR(500), capacity INTEGER, created_at DATETIME
                );
                CREATE TABLE khateb (
                    id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL,
                    phone VARCHAR(20), current_topic VARCHAR(300),
                    mosques_visited TEXT, availability_mode VARCHAR(20),
                    alternate_offset INTEGER, forbidden_mosques TEXT,
                    password_hash VARCHAR(255), is_active INTEGER, created_at DATETIME
                );
                CREATE TABLE assignment (
                    id INTEGER PRIMARY KEY, khateb_id INTEGER NOT NULL,
                    mosque_id INTEGER NOT NULL, week_date DATE NOT NULL,
                    khutba_topic VARCHAR(300) NOT NULL, status VARCHAR(20),
                    replacement_of_id INTEGER, created_at DATETIME
                );
                CREATE TABLE weekly_schedule (
                    id INTEGER PRIMARY KEY, week_date DATE NOT NULL UNIQUE,
                    khateb_ids TEXT, created_at DATETIME
                );
                CREATE TABLE app_setting (
                    "key" VARCHAR(100) PRIMARY KEY, value TEXT, updated_at DATETIME
                );
                INSERT INTO mosque (id, name, address, capacity) VALUES (1, 'مسجد قديم ', 'الحي', NULL);
                INSERT INTO mosque (id, name, address, capacity) VALUES (2, 'مسجد ثان', '', 100);
                INSERT INTO khateb (id, name, phone, current_topic, mosques_visited, availability_mode, alternate_offset, forbidden_mosques, password_hash, is_active)
                VALUES (7, 'الشيخ القديم', '01012345678', 'موضوع قديم', '[1]', 'alternate', 2, '[2]', 'hash123', 1);
                INSERT INTO app_setting ("key", value) VALUES ('admin_password_hash', 'admin-hash-legacy');
                INSERT INTO app_setting ("key", value) VALUES ('register_token_abc', 'ignored');
            """)
            conn.commit()
            conn.close()

            migrated = migrate_legacy_sqlite_file(tmp_path)
            self.assertTrue(migrated)

            check = sqlite3.connect(tmp_path)
            check.row_factory = sqlite3.Row
            m1 = dict(check.execute("SELECT * FROM mosque WHERE id=1").fetchone())
            self.assertEqual(m1['name'], 'مسجد قديم')
            self.assertEqual(m1['capacity'], 0)

            k7 = dict(check.execute("SELECT * FROM khateb WHERE id=7").fetchone())
            self.assertEqual(k7['initial_visited_mosques'], '[1]')
            self.assertEqual(k7['alternate_offset'], 0)
            self.assertEqual(k7['forbidden_mosques'], '[2]')
            self.assertEqual(k7['current_cycle'], 1)
            self.assertNotIn('mosques_visited', k7)
            self.assertNotIn('current_topic', k7)

            assign_cols = [r[1] for r in check.execute("PRAGMA table_info(assignment)").fetchall()]
            self.assertNotIn('khutba_topic', assign_cols)
            self.assertIn('cycle_number', assign_cols)

            admin_pw = check.execute("SELECT value FROM app_setting WHERE key='admin_password_hash'").fetchone()
            self.assertEqual(admin_pw[0], 'admin-hash-legacy')
            tok = check.execute("SELECT value FROM app_setting WHERE key='register_token_abc'").fetchone()
            self.assertIsNone(tok)
            check.close()
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    # 13. استعادة قاعدة بيانات تالفة عبر الواجهة لا تعطب السيرفر وتحفظ القاعدة الحالية
    def test_backup_restore_rejects_corrupt_file_safely(self):
        import io
        self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=2)
        self.login_as_admin()

        resp = self.client.post('/settings/backup/restore', data={
            'backup_file': (io.BytesIO(b'not a sqlite database!'), 'bad.db')
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('تالف أو ليس قاعدة بيانات SQLite صالحة', resp.get_data(as_text=True))
        # القاعدة الحالية لم تتأثر
        self.assertEqual(Mosque.query.count(), 2)
        self.assertEqual(Khateb.query.count(), 2)

    # 14. رسالة الدعوة الثابتة وزر الاعتذار في أسفل بوابة الخطيب مع نافذة التثبيت
    def test_khateeb_portal_dawah_banner_and_bottom_apology_modal(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=2)
        friday = self.engine.get_current_friday()
        ok, _, _, _ = self.engine.distribute_for_week(friday)
        self.assertTrue(ok)

        self.login_as_khateb(khatebs[0])
        resp = self.client.get('/my')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # الرسالة الثابتة عن شرف الدعوة إلى الله والآيات والحديث
        self.assertIn('dawahReminderCard', html)
        self.assertIn('وَمَنْ أَحْسَنُ قَوْلًا', html)
        self.assertIn('لَأَنْ يَهْدِيَ اللَّهُ بِكَ رَجُلًا وَاحِدًا', html)

        # زر الاعتذار في أسفل الصفحة (بعد بطاقة تقدم الدورة) ومعه نافذة التثبيت بالخيارين
        self.assertIn('apologizeBottomSection', html)
        self.assertIn('apologizeConfirmModal', html)
        self.assertIn('مصمم على الاعتذار', html)
        self.assertIn('استعنت بالله', html)
        self.assertGreater(html.index('apologizeBottomSection'), html.index('تقدم الدورة الحالية'))

    # 15. عرض المساجد التي لم يتوفر لها خطباء أسفل جدول التوزيع
    def test_unassigned_mosques_shown_below_distribution_when_shortage(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=4, num_khatebs=2)
        friday = self.engine.get_current_friday()
        ok, _, assignments, _ = self.engine.distribute_for_week(friday)
        self.assertTrue(ok)
        self.assertEqual(len(assignments), 2)

        assigned_mosque_ids = {a.mosque_id for a in assignments}
        unassigned_names = [m.name for m in mosques if m.id not in assigned_mosque_ids]
        self.assertEqual(len(unassigned_names), 2)

        self.login_as_admin()
        dist_html = self.client.get(f'/distribution?date={friday.strftime("%Y-%m-%d")}').get_data(as_text=True)
        self.assertIn('unassignedMosquesCard', dist_html)
        card_part = dist_html.split('unassignedMosquesCard')[1].split('جدول الخطباء الاحتياطي')[0]
        for name in unassigned_names:
            self.assertIn(name, card_part)
        for m in mosques:
            if m.id in assigned_mosque_ids:
                self.assertNotIn(m.name, card_part)

    # 16. تسمية الدورة بموضوع الخطبة والعودة التلقائية للتسمية الرقمية بعد انتهاء الدورة
    def test_cycle_topic_label_and_auto_reset_on_next_cycle(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=2)
        k1, k2 = khatebs

        # المدير يضبط موضوع الدورة للخطيب الأول من نموذج التعديل
        self.login_as_admin()
        resp_edit = self.client.post(f'/khateb/{k1.id}/edit', data={
            'name': k1.name,
            'phone': k1.phone,
            'availability_mode': 'always',
            'cycle_topic': 'بر الوالدين',
        }, follow_redirects=True)
        self.assertEqual(resp_edit.status_code, 200)

        # الخطيب الثاني يضبط موضوع دورته من صفحته الشخصية (/my/profile)
        self.login_as_khateb(k2)
        resp_prof = self.client.post('/my/profile', data={
            'availability_mode': 'always',
            'cycle_topic': 'الصدق والأمانة',
        }, follow_redirects=True)
        self.assertEqual(resp_prof.status_code, 200)

        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)
        f3 = f2 + timedelta(days=7)

        # الأسبوع الأول والثاني (الدورة 1)
        ok1, _, _, _ = self.engine.distribute_for_week(f1)
        ok2, _, _, _ = self.engine.distribute_for_week(f2)
        self.assertTrue(ok1 and ok2)

        k1_db = db.session.get(Khateb, k1.id)
        k2_db = db.session.get(Khateb, k2.id)
        self.assertEqual(k1_db.get_cycle_label(), 'الدورة 1: بر الوالدين')
        self.assertEqual(k2_db.get_cycle_label(), 'الدورة 1: الصدق والأمانة')

        # التحقق من الظهور في /khutbas و /distribution دون التأثير على نص الواتساب
        self.login_as_admin()
        khutbas_html = self.client.get('/khutbas').get_data(as_text=True)
        self.assertIn('الدورة 1: بر الوالدين', khutbas_html)
        self.assertIn('الدورة 1: الصدق والأمانة', khutbas_html)

        dist_html = self.client.get(f'/distribution?date={f1.strftime("%Y-%m-%d")}').get_data(as_text=True)
        self.assertIn('الدورة 1: بر الوالدين', dist_html)
        wa_part = dist_html.split('id="whatsappPayload"')[1].split('</textarea>')[0]
        self.assertNotIn('بر الوالدين', wa_part)
        self.assertNotIn('الصدق والأمانة', wa_part)

        # الأسبوع الثالث: ينتقل الخطيبان تلقائياً للدورة 2 ويعود المسمى التلقائي (الدورة 2)
        ok3, _, a3, _ = self.engine.distribute_for_week(f3)
        self.assertTrue(ok3)
        self.assertEqual(len(a3), 2)

        k1_db = db.session.get(Khateb, k1.id)
        self.assertEqual(k1_db.current_cycle, 2)
        self.assertEqual(k1_db.get_active_cycle_topic(), '')
        self.assertEqual(k1_db.get_cycle_label(), 'الدورة 2')

        self.login_as_khateb(k1_db)
        my_html = self.client.get('/my').get_data(as_text=True)
        self.assertIn('الدورة 2', my_html)
        self.assertNotIn('الدورة 2: بر الوالدين', my_html)

    # 17. زر نسخ جدول التوزيع للواتساب في بوابة الخطيب (/my)
    def test_khateeb_portal_whatsapp_copy_button_and_payload(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=3)
        friday = self.engine.get_current_friday()
        ok, _, assignments, reserves = self.engine.distribute_for_week(friday)
        self.assertTrue(ok)
        self.assertEqual(len(reserves), 1)

        assigned_khateb = db.session.get(Khateb, assignments[0].khateb_id)
        self.login_as_khateb(assigned_khateb)

        my_html = self.client.get('/my').get_data(as_text=True)
        self.assertIn('myCopyWhatsAppBtn', my_html)
        self.assertIn('نسخ للواتساب', my_html)
        self.assertIn('id="whatsappPayload"', my_html)
        wa_part = my_html.split('id="whatsappPayload"')[1].split('</textarea>')[0]
        self.assertIn(mosques[0].name, wa_part)
        self.assertIn(mosques[1].name, wa_part)
        self.assertIn(reserves[0].name, wa_part)

        # بعد اعتذار الخطيب، يظل الجدول المحدث قابلاً للنسخ من بوابته
        resp_ap = self.client.post(f'/my/apologize/{assignments[0].id}', follow_redirects=True)
        self.assertEqual(resp_ap.status_code, 200)
        my_after = resp_ap.get_data(as_text=True)
        self.assertIn('myCopyWhatsAppBtn', my_after)
        wa_after = my_after.split('id="whatsappPayload"')[1].split('</textarea>')[0]
        self.assertIn(reserves[0].name, wa_after)

    # 18. إزالة المساجد المزارة في الدورة الحالية من لوحة الخطيب دون مسح السجل التاريخي
    def test_admin_can_remove_system_visited_mosque_without_deleting_history(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=2, num_khatebs=2)
        self.login_as_admin()
        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)

        ok, _, a1, _ = self.engine.distribute_for_week(f1)
        self.assertTrue(ok)
        assign_k0 = next(a for a in a1 if a.khateb_id == khatebs[0].id)
        visited_mid = assign_k0.mosque_id
        other_mid = mosques[1].id if visited_mid == mosques[0].id else mosques[0].id

        # قبل التعديل: المسجد الذي زاره في f1 غير متوافق في f2
        self.assertFalse(self.engine.is_khateb_compatible_for_mosque(khatebs[0], visited_mid, f2))
        self.assertTrue(self.engine.is_khateb_compatible_for_mosque(khatebs[0], other_mid, f2))

        # فتح صفحة الخطباء: مربعات الدورة الحالية لم تعد مقفلة (disabled)
        khutbas_html = self.client.get('/khutbas').get_data(as_text=True)
        self.assertNotIn('cb.disabled = true;', khutbas_html)

        # المدير يزيل المسجد المزار من لوحة تعديل الخطيب
        resp = self.client.post(f'/khateb/{khatebs[0].id}/edit', data={
            'name': khatebs[0].name,
            'phone': khatebs[0].phone,
            'availability_mode': 'always',
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        k0_refreshed = db.session.get(Khateb, khatebs[0].id)
        self.assertEqual(k0_refreshed.get_visited_mosques_in_cycle(), [])
        self.assertTrue(self.engine.is_khateb_compatible_for_mosque(k0_refreshed, visited_mid, f2))

        # السجل التاريخي لجمعة f1 ما زال موجوداً ومؤكداً وإحصائية الراحة سليمة
        hist = db.session.get(Assignment, assign_k0.id)
        self.assertIsNotNone(hist)
        self.assertEqual(hist.status, 'confirmed')
        self.assertEqual(hist.cycle_number, 0)
        cp, cr = self.engine.compute_rest_stats(k0_refreshed.id, f2)
        self.assertEqual((cp, cr), (1, 0))

    # 19. التبديل اليدوي المقيّد بالخيارات المتوافقة فقط (احتياط متوافق + تبديل ثنائي + مسجد شاغر)
    def test_strict_compatible_manual_swap_and_reserve_replacement(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=4)
        self.login_as_admin()
        f1 = self.engine.get_current_friday()

        # جعل الاحتياط المتوقع (khatebs[3]) زار المسجد 3 مسبقاً، فهو متوافق مع 1 و 2 فقط
        khatebs[3].set_initial_visited_mosques([mosques[2].id])
        # جعل khatebs[2] يستثني المسجد 1
        khatebs[2].set_forbidden_mosques([mosques[0].id])
        db.session.commit()

        ok, _, assigns, reserves = self.engine.distribute_for_week(f1)
        self.assertTrue(ok)
        self.assertEqual(len(assigns), 3)
        self.assertEqual(len(reserves), 1)

        a_m1 = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[0].id, status='confirmed').first()
        a_m3 = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[2].id, status='confirmed').first()
        res_k = reserves[0]

        if res_k.id == khatebs[3].id:
            opts_m3 = self.engine.get_compatible_swap_options(a_m3.id)
            self.assertNotIn(res_k.id, [c['khateb_id'] for c in opts_m3['reserve_candidates']])
            ok_bad, _ = self.engine.manual_replace_or_swap(a_m3.id, 'reserve', res_k.id)
            self.assertFalse(ok_bad)

            old_k1_id = a_m1.khateb_id
            resp_swap = self.client.post(f'/assignment/{a_m1.id}/swap', data={
                'selection': f'reserve:{res_k.id}'
            }, follow_redirects=True)
            self.assertEqual(resp_swap.status_code, 200)
            new_a_m1 = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[0].id, status='confirmed').first()
            self.assertEqual(new_a_m1.khateb_id, res_k.id)
            self.assertFalse(self.engine.has_recent_uncompensated_apology(db.session.get(Khateb, old_k1_id), f1 + timedelta(days=7)))

            sched = WeeklySchedule.query.filter_by(week_date=f1).first()
            self.assertIn(old_k1_id, sched.get_reserve_khateb_ids())
            self.assertNotIn(res_k.id, sched.get_reserve_khateb_ids())

        # التبديل الثنائي المتوافق بين مسجدي 2 و 3 واختبار رفض غير المتوافق
        a_m1_cur = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[0].id, status='confirmed').first()
        a_m2_cur = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[1].id, status='confirmed').first()
        a_m3_cur = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[2].id, status='confirmed').first()

        if a_m3_cur.khateb_id == khatebs[2].id:
            ok_forbidden_swap, _ = self.engine.manual_replace_or_swap(a_m1_cur.id, 'swap', a_m3_cur.id)
            self.assertFalse(ok_forbidden_swap)

        opts_m2 = self.engine.get_compatible_swap_options(a_m2_cur.id)
        swap_ids = [s['assignment_id'] for s in opts_m2['swap_candidates']]
        if a_m3_cur.id in swap_ids:
            k_before_m2 = a_m2_cur.khateb_id
            k_before_m3 = a_m3_cur.khateb_id
            ok_sw, _ = self.engine.manual_replace_or_swap(a_m2_cur.id, 'swap', a_m3_cur.id)
            self.assertTrue(ok_sw)
            self.assertEqual(Assignment.query.filter_by(week_date=f1, mosque_id=mosques[1].id, status='confirmed').first().khateb_id, k_before_m3)
            self.assertEqual(Assignment.query.filter_by(week_date=f1, mosque_id=mosques[2].id, status='confirmed').first().khateb_id, k_before_m2)

        # تعيين خطيب متوافق لمسجد شاغر
        a_m2_now = Assignment.query.filter_by(week_date=f1, mosque_id=mosques[1].id, status='confirmed').first()
        freed_kid = a_m2_now.khateb_id
        db.session.delete(a_m2_now)
        db.session.commit()
        resp_assign = self.client.post('/distribution/assign', data={
            'target_date': f1.strftime('%Y-%m-%d'),
            'mosque_id': str(mosques[1].id),
            'khateb_id': str(freed_kid),
        }, follow_redirects=True)
        self.assertEqual(resp_assign.status_code, 200)
        self.assertIsNotNone(Assignment.query.filter_by(week_date=f1, mosque_id=mosques[1].id, khateb_id=freed_kid, status='confirmed').first())

    # 20. إتاحة تعديل المساجد المزارة للدورة الحالية في الدورة 2 أو 3 أو أي دورة من لوحة الإدارة
    def test_admin_can_edit_visited_mosques_in_cycle_2_and_3(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=4, num_khatebs=1)
        k = khatebs[0]
        self.login_as_admin()
        f1 = self.engine.get_current_friday()
        f2 = f1 + timedelta(days=7)

        # سيناريو مشابه لحالة الخطيب في الواقع: أنهى الدورة الأولى وبانتقاله للدورة 2 لديه تعيين في مسجد 1
        k.set_initial_visited_mosques([m.id for m in mosques])
        k.current_cycle = 2
        a_c2 = Assignment(
            khateb_id=k.id,
            mosque_id=mosques[0].id,
            week_date=f1,
            cycle_number=2,
            status='confirmed'
        )
        db.session.add(a_c2)
        db.session.commit()

        # المساجد المحفوظة في الدورة 1 لا تتسرب للدورة 2
        self.assertEqual(k.get_visited_mosques_in_cycle(), [mosques[0].id])

        # 1) في الدورة 2: المدير يضيف مسجد 2 ومسجد 3 مع بقاء مسجد 1 الموزع بالنظام
        resp_c2 = self.client.post(f'/khateb/{k.id}/edit', data={
            'name': k.name,
            'phone': k.phone,
            'availability_mode': 'always',
            'initial_visited_mosques': [str(mosques[0].id), str(mosques[1].id), str(mosques[2].id)],
        }, follow_redirects=True)
        self.assertEqual(resp_c2.status_code, 200)

        k_ref = db.session.get(Khateb, k.id)
        expected_c2 = sorted([mosques[0].id, mosques[1].id, mosques[2].id])
        self.assertEqual(k_ref.get_visited_mosques_in_cycle(), expected_c2)
        self.assertFalse(self.engine.is_khateb_compatible_for_mosque(k_ref, mosques[1].id, f2))
        self.assertFalse(self.engine.is_khateb_compatible_for_mosque(k_ref, mosques[2].id, f2))
        self.assertTrue(self.engine.is_khateb_compatible_for_mosque(k_ref, mosques[3].id, f2))

        # تأكيد أن بيانات الدورة 1 الأصلية لم تتأثر
        self.assertEqual(k_ref.get_initial_visited_mosques(), sorted([m.id for m in mosques]))
        khutbas_html = self.client.get('/khutbas').get_data(as_text=True)
        self.assertIn('زار 3 مسجداً', khutbas_html)

        # 2) إزالة مسجد 1 (الموزع بالنظام في الدورة 2) مع الإبقاء على مسجد 2 فقط
        resp_c2_edit = self.client.post(f'/khateb/{k.id}/edit', data={
            'name': k.name,
            'phone': k.phone,
            'availability_mode': 'always',
            'initial_visited_mosques': [str(mosques[1].id)],
        }, follow_redirects=True)
        self.assertEqual(resp_c2_edit.status_code, 200)
        k_ref = db.session.get(Khateb, k.id)
        self.assertEqual(k_ref.get_visited_mosques_in_cycle(), [mosques[1].id])
        self.assertEqual(db.session.get(Assignment, a_c2.id).cycle_number, 0)
        self.assertTrue(self.engine.is_khateb_compatible_for_mosque(k_ref, mosques[0].id, f2))

        # 3) في الدورة 3: تبدأ نظيفة، والمدير يحدد مسجداً يدوياً ويحفظه بنجاح
        k_ref.current_cycle = 3
        db.session.commit()
        self.assertEqual(k_ref.get_visited_mosques_in_cycle(), [])

        resp_c3 = self.client.post(f'/khateb/{k.id}/edit', data={
            'name': k.name,
            'phone': k.phone,
            'availability_mode': 'always',
            'initial_visited_mosques': [str(mosques[3].id)],
        }, follow_redirects=True)
        self.assertEqual(resp_c3.status_code, 200)
        k_ref = db.session.get(Khateb, k.id)
        self.assertEqual(k_ref.get_visited_mosques_in_cycle(), [mosques[3].id])
        self.assertEqual(k_ref.get_visited_mosques_in_cycle(cycle=2), [mosques[1].id])

    # 21. عدالة توزيع الراحات للخطباء الدائمين وعدم تكرار نمط (راحة-خطبة-راحة) لمن لديه مساجد مزارة أكثر
    def test_always_khateb_with_more_initial_visits_gets_fair_rest_rotation(self):
        # الخوارزمية تستخدم jitter عشوائياً لتفادي التعادل؛ تثبيته يجعل اختبار العدالة حتمياً
        random.seed(42)
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=4, num_khatebs=6)
        # جعل خطيب دائم لديه مساجد مزارة مسبقاً أكثر من زملائه
        khatebs[0].set_initial_visited_mosques([mosques[0].id, mosques[1].id, mosques[2].id])
        db.session.commit()

        f1 = self.engine.get_current_friday()
        for w in range(6):
            ok, _, _, _ = self.engine.distribute_for_week(f1 + timedelta(days=7 * w))
            self.assertTrue(ok)

        counts = {}
        for k in khatebs:
            counts[k.id] = Assignment.query.filter_by(khateb_id=k.id, status='confirmed').count()

        # المتوسط المثالي لـ 24 تكليفاً على 6 خطباء هو 4 خطب لكل خطيب؛ نتحقق من تقارب العدالة وتفادي ظلم الخطيب الأول
        self.assertGreaterEqual(counts[khatebs[0].id], 4)
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)


    # 22. لا مسجد شاغر عند شحّ الخطباء المسموح لمسجد مميز: حافة إنقاذ تُستثنى من الدورة
    def test_no_empty_mosque_when_only_two_khatebs_allowed(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=14, num_khatebs=16)
        privileged = {khatebs[0].id, khatebs[1].id}
        for k in khatebs:
            if k.id not in privileged:
                k.set_forbidden_mosques([mosques[0].id])
        db.session.commit()

        f1 = self.engine.get_current_friday()
        previous_mosque1_khateb = None
        for w in range(4):
            week = f1 + timedelta(days=7 * w)
            ok, _, assigns, _ = self.engine.distribute_for_week(week)
            self.assertTrue(ok)
            self.assertEqual(len(assigns), 14, f"مسجد شاغر في الأسبوع {w + 1}")

            a_m1 = next(a for a in assigns if a.mosque_id == mosques[0].id)
            self.assertIn(a_m1.khateb_id, privileged)
            if previous_mosque1_khateb is not None:
                self.assertNotEqual(a_m1.khateb_id, previous_mosque1_khateb)
            previous_mosque1_khateb = a_m1.khateb_id

            # الأسبوع الثالث فما بعد: الخطيبان زارا المسجد في دورتهما، فيُستخدم الإنقاذ
            if w >= 2:
                saved = Assignment.query.filter_by(
                    week_date=week, mosque_id=mosques[0].id, status='confirmed'
                ).first()
                self.assertEqual(saved.cycle_number, 0)
            db.session.expire_all()

    # 23. السلوك الطبيعي لا يتغير: لا حواف إنقاذ حين تتوفر مساجد غير مزارة
    def test_fallback_not_used_when_normal_candidates_exist(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=4, num_khatebs=6)
        f1 = self.engine.get_current_friday()
        for w in range(4):
            ok, _, assigns, _ = self.engine.distribute_for_week(f1 + timedelta(days=7 * w))
            self.assertTrue(ok)
            self.assertEqual(len(assigns), 4)
            self.assertTrue(all(a.cycle_number > 0 for a in assigns))

    # 24. الاستثناء التلقائي لا يُضعف فحص التوافق اليدوي
    def test_manual_compatibility_stays_strict_after_fallback(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=4)
        k = khatebs[0]
        f1 = self.engine.get_current_friday()
        db.session.add(Assignment(
            khateb_id=k.id,
            mosque_id=mosques[0].id,
            week_date=f1,
            cycle_number=k.current_cycle,
            status='confirmed'
        ))
        db.session.commit()
        db.session.expire_all()
        self.assertFalse(self.engine.is_khateb_compatible_for_mosque(
            db.session.get(Khateb, k.id), mosques[0].id, f1 + timedelta(days=7)
        ))

    # 25. الجمعة السابقة للمعلومة فقط وحذفها يحذف سجل العرض فقط مع حفظ التعيينات والمساجد المزارة
    def test_past_friday_is_read_only_and_delete_preserves_visited_mosques(self):
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=4)
        self.login_as_admin()

        current_friday = self.engine.get_current_friday()
        past_friday = current_friday - timedelta(days=14)
        older_empty_friday = current_friday - timedelta(days=21)
        ok, _, past_assigns, _ = self.engine.distribute_for_week(past_friday)
        self.assertTrue(ok)
        self.assertEqual(len(past_assigns), 3)

        expected_pairs = {a.khateb_id: a.mosque_id for a in past_assigns}
        sample_assignment = past_assigns[0]
        sample_khateb = db.session.get(Khateb, sample_assignment.khateb_id)
        reserve_k = next(k for k in khatebs if k.id not in expected_pairs)

        # 1) واجهة الجمعة السابقة للعرض والمعلومة فقط (بدون أزرار توزيع أو تعديل أو حذف تعيين)
        past_html = self.client.get(f'/distribution?date={past_friday.strftime("%Y-%m-%d")}').get_data(as_text=True)
        self.assertIn('سابقة (للعرض والمعلومة فقط)', past_html)
        self.assertIn('إزالة من سجل العرض', past_html)
        self.assertNotIn('/distribution/create', past_html)
        self.assertNotIn(f'/assignment/{sample_assignment.id}/swap', past_html)
        self.assertNotIn(f'/assignment/{sample_assignment.id}/apologize', past_html)
        self.assertNotIn(f'/assignment/{sample_assignment.id}/delete', past_html)

        # 2) رفض إنشاء توزيع لجمعة سابقة (فارغة أو موزعة)
        resp_empty_create = self.client.post('/distribution/create', data={
            'target_date': older_empty_friday.strftime('%Y-%m-%d')
        }, follow_redirects=True)
        self.assertEqual(resp_empty_create.status_code, 200)
        self.assertEqual(Assignment.query.filter_by(week_date=older_empty_friday).count(), 0)
        self.assertIsNone(WeeklySchedule.query.filter_by(week_date=older_empty_friday).first())

        resp_past_create = self.client.post('/distribution/create', data={
            'target_date': past_friday.strftime('%Y-%m-%d')
        }, follow_redirects=True)
        self.assertEqual(resp_past_create.status_code, 200)

        # 3) رفض التبديل والاعتذار وحذف التعيين الفردي على الجمعة السابقة
        self.client.post(f'/assignment/{sample_assignment.id}/swap', data={
            'selection': f'reserve:{reserve_k.id}'
        }, follow_redirects=True)
        self.client.post(f'/assignment/{sample_assignment.id}/apologize', follow_redirects=True)
        self.client.post(f'/assignment/{sample_assignment.id}/delete', follow_redirects=True)
        self.client.post('/distribution/assign', data={
            'target_date': past_friday.strftime('%Y-%m-%d'),
            'mosque_id': str(mosques[0].id),
            'khateb_id': str(reserve_k.id),
        }, follow_redirects=True)

        # التحقق من بقاء التعيينات الماضية مطابقة تماماً دون أي تغيير
        db.session.expire_all()
        preserved = Assignment.query.filter_by(week_date=past_friday, status='confirmed').all()
        self.assertEqual({a.khateb_id: a.mosque_id for a in preserved}, expected_pairs)

        # رفض اعتذار الخطيب عن جمعة سابقة من بوابته
        self.login_as_khateb(sample_khateb)
        self.client.post(f'/my/apologize/{sample_assignment.id}', follow_redirects=True)
        self.assertEqual(
            db.session.get(Assignment, sample_assignment.id).status,
            'confirmed'
        )

        # 4) حذف توزيعة الجمعة السابقة من سجل العرض للتنظيف مع بقاء التعيينات والمساجد المزارة محفوظة
        self.login_as_admin()
        self.client.post('/distribution/delete', data={
            'target_date': past_friday.strftime('%Y-%m-%d'),
            'redirect_date': current_friday.strftime('%Y-%m-%d'),
        }, follow_redirects=True)

        self.assertIsNone(WeeklySchedule.query.filter_by(week_date=past_friday).first())
        self.assertEqual(Assignment.query.filter_by(week_date=past_friday, status='confirmed').count(), 3)

        # المساجد المزارة لكل خطيب في الدورة لا تزال محفوظة ولا تُعاد في التوزيع القادم
        for kid, mid in expected_pairs.items():
            k_obj = db.session.get(Khateb, kid)
            self.assertIn(mid, k_obj.get_visited_mosques_in_cycle())

        ok_curr, _, curr_assigns, _ = self.engine.distribute_for_week(current_friday)
        self.assertTrue(ok_curr)
        for a in curr_assigns:
            if a.khateb_id in expected_pairs:
                self.assertNotEqual(a.mosque_id, expected_pairs[a.khateb_id])

        # 5) التحقق من حد يوم الجمعة نفسه مقابل اليوم التالي (مثال 18-12 مقابل 19-12)
        from unittest.mock import patch
        from datetime import date as real_date

        class SameFridayDate(real_date):
            @classmethod
            def today(cls):
                return current_friday

        class NextDayDate(real_date):
            @classmethod
            def today(cls):
                return current_friday + timedelta(days=1)

        with patch('app.date', SameFridayDate):
            same_day_html = self.client.get(
                f'/distribution?date={current_friday.strftime("%Y-%m-%d")}'
            ).get_data(as_text=True)
            self.assertNotIn('سابقة (للعرض والمعلومة فقط)', same_day_html)
            self.assertIn('مسح هذا التوزيع', same_day_html)

        with patch('app.date', NextDayDate):
            next_day_html = self.client.get(
                f'/distribution?date={current_friday.strftime("%Y-%m-%d")}'
            ).get_data(as_text=True)
            self.assertIn('سابقة (للعرض والمعلومة فقط)', next_day_html)
            self.assertIn('إزالة من سجل العرض', next_day_html)
            self.assertNotIn('/distribution/create', next_day_html)

    def test_skip_rest_rotation_admin_ui_and_persistence(self):
        """التحقق من حفظ وعرض خيار استثناء الخطيب من دورات الراحة وعدم تأثره بملف الخطيب الشخصي"""
        self.login_as_admin()

        # إضافة خطيب جديد مع تفعيل خيار عدم الدخول في دورات الراحة
        resp = self.client.post('/khateb/add', data={
            'name': 'الشيخ سعيد الدائم',
            'phone': '0509990001',
            'password': '123456',
            'availability_mode': 'always',
            'skip_rest_rotation': '1',
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        k = Khateb.query.filter_by(phone='0509990001').first()
        self.assertIsNotNone(k)
        self.assertTrue(k.skip_rest_rotation)

        page_html = self.client.get('/khutbas').get_data(as_text=True)
        self.assertIn('km_skip_rest_rotation', page_html)
        self.assertIn('بدون راحة', page_html)
        self.assertIn('"skip_rest_rotation": true', page_html)

        # إلغاء التفعيل من شاشة التعديل
        self.client.post(f'/khateb/{k.id}/edit', data={
            'name': k.name,
            'phone': k.phone,
            'availability_mode': 'always',
        }, follow_redirects=True)
        db.session.refresh(k)
        self.assertFalse(k.skip_rest_rotation)

        # إعادة التفعيل من شاشة التعديل
        self.client.post(f'/khateb/{k.id}/edit', data={
            'name': k.name,
            'phone': k.phone,
            'availability_mode': 'always',
            'skip_rest_rotation': '1',
        }, follow_redirects=True)
        db.session.refresh(k)
        self.assertTrue(k.skip_rest_rotation)

        # تحديث الخطيب لملفه الشخصي لا يمسح إعداد الإدارة
        self.login_as_khateb(k)
        self.client.post('/my/profile', data={
            'availability_mode': 'always',
            'cycle_topic': 'الصبر',
        }, follow_redirects=True)
        db.session.refresh(k)
        self.assertTrue(k.skip_rest_rotation)

        # التحقق من أن to_dict يعكس الحقل
        self.assertTrue(k.to_dict()['skip_rest_rotation'])

    def test_skip_rest_rotation_preaches_every_week_and_allows_apology(self):
        """الخطيب المستثنى من دورات الراحة يخطب كل جمعة مع بقاء الغياب المسبق والاعتذار والبديل كما هي"""
        random.seed(42)
        mosques, khatebs = self.create_mosques_and_khatebs(num_mosques=3, num_khatebs=6)
        k_no_rest = khatebs[0]
        k_no_rest.skip_rest_rotation = True
        db.session.commit()

        start_friday = self.engine.get_current_friday()
        # 8 أسابيع متتالية (أكثر من دورتين كاملتين) مع وجود 3 خطباء احتياط أسبوعياً
        for i in range(8):
            week_d = start_friday + timedelta(days=7 * i)
            ok, msg, assigns, reserves = self.engine.distribute_for_week(week_d)
            self.assertTrue(ok, msg)
            assigned_ids = {a.khateb_id for a in assigns}
            reserve_ids = {r.id for r in reserves}
            self.assertIn(k_no_rest.id, assigned_ids, f"يجب أن يخطب في الأسبوع {i + 1}")
            self.assertNotIn(k_no_rest.id, reserve_ids)

        # الغياب المسبق لظرف طارئ ما زال يعمل بشكل طبيعي
        week_9 = start_friday + timedelta(days=7 * 8)
        k_no_rest.set_unavailable_dates([week_9.strftime('%Y-%m-%d')])
        db.session.commit()
        ok9, msg9, assigns9, reserves9 = self.engine.distribute_for_week(week_9)
        self.assertTrue(ok9, msg9)
        self.assertNotIn(k_no_rest.id, {a.khateb_id for a in assigns9})
        self.assertNotIn(k_no_rest.id, {r.id for r in reserves9})

        # يعود للخطابة مباشرة في الأسبوع العاشر، ويمكنه الاعتذار بعد التوزيع ويعوّض من الاحتياط
        week_10 = start_friday + timedelta(days=7 * 9)
        ok10, msg10, assigns10, _ = self.engine.distribute_for_week(week_10)
        self.assertTrue(ok10, msg10)
        target_a = next((a for a in assigns10 if a.khateb_id == k_no_rest.id), None)
        self.assertIsNotNone(target_a)

        ap_ok, ap_msg, replacement = self.engine.apologize_and_reassign(target_a.id)
        self.assertTrue(ap_ok, ap_msg)
        self.assertIsNotNone(replacement)
        self.assertNotEqual(replacement.id, k_no_rest.id)
        self.assertEqual(db.session.get(Assignment, target_a.id).status, 'apologized')

        # أولوية عدم الراحة تبقى أقل من عقوبة حافة الإنقاذ (لا تكسر الدورة أمام خطيب غير مزار)
        self.assertLess(self.engine.NO_REST_PRIORITY_BONUS, 1000)

    def test_ensure_schema_adds_skip_rest_rotation_column(self):
        """ترحيل قاعدة بيانات قديمة بدون عمود skip_rest_rotation يضيفه تلقائياً بقيمة افتراضية 0"""
        import os
        import sqlite3
        import tempfile
        from app import ensure_schema

        fd, tmp_db = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        try:
            conn = sqlite3.connect(tmp_db)
            conn.execute("""
                CREATE TABLE khateb (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL
                )
            """)
            conn.execute("INSERT INTO khateb (id, name, phone) VALUES (1, 'خطيب قديم', '0501112223')")
            conn.commit()
            conn.close()

            ensure_schema(tmp_db)

            conn = sqlite3.connect(tmp_db)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(khateb)").fetchall()]
            val = conn.execute("SELECT skip_rest_rotation FROM khateb WHERE id = 1").fetchone()[0]
            conn.close()

            self.assertIn('skip_rest_rotation', cols)
            self.assertEqual(val, 0)
        finally:
            if os.path.exists(tmp_db):
                os.remove(tmp_db)


if __name__ == '__main__':
    unittest.main()
