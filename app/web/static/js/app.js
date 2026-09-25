// Web Admin Panel Interactive JS

function showToast(message, type = 'primary') {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = 'toast';
  const colorMap = {
    primary: '#6366f1',
    success: '#10b981',
    danger: '#ef4444',
    warning: '#f59e0b'
  };
  toast.style.borderRightColor = colorMap[type] || colorMap.primary;

  const iconMap = {
    primary: 'ℹ️',
    success: '✅',
    danger: '❌',
    warning: '⚠️'
  };

  toast.innerHTML = `<span>${iconMap[type] || 'ℹ️'}</span> <div>${message}</div>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(-100%)';
    toast.style.transition = 'all 0.3s ease';
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}

function openModal(modalId) {
  const el = document.getElementById(modalId);
  if (el) {
    el.classList.add('active');
  }
}

function closeModal(modalId) {
  const el = document.getElementById(modalId);
  if (el) {
    el.classList.remove('active');
  }
}

// Close modal when clicking backdrop
document.addEventListener('click', (e) => {
  if (e.target.classList.contains('modal-backdrop')) {
    e.target.classList.remove('active');
  }
});

// View Receipt Image modal
function viewReceipt(imageUrl, orderNumber) {
  const modal = document.getElementById('receipt-modal');
  const img = document.getElementById('receipt-modal-img');
  const title = document.getElementById('receipt-modal-title');
  if (modal && img) {
    img.src = imageUrl;
    if (title) title.innerText = `فیش واریزی سفارش ${orderNumber}`;
    openModal('receipt-modal');
  }
}

// Instant dollar update trigger
async function triggerDollarUpdate() {
  const btn = document.getElementById('btn-dollar-update');
  const origText = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '⏳ در حال دریافت نرخ روز...';
  }

  try {
    const res = await fetch('/admin/api/update-rates', { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      const currName = (data.currency === 'AED') ? 'درهم امارات' : 'دلار';
      showToast(`نرخ ${currName} به روز شد: ${Number(data.rate).toLocaleString()} تومان (${data.updated_count} کالا آپدیت شد)`, 'success');
      setTimeout(() => location.reload(), 1200);
    } else {
      showToast(data.detail || 'خطا در استعلام نرخ ارز', 'danger');
    }
  } catch (err) {
    showToast('خطا در برقراری ارتباط با سرور', 'danger');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = origText;
    }
  }
}

// 1-Click Approve Receipt from Web
async function approveOrder(orderId) {
  if (!confirm('آیا از تایید این فیش و کسر موجودی انبار اطمینان دارید؟')) return;

  try {
    const res = await fetch(`/admin/api/orders/${orderId}/approve`, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast('سفارش با موفقیت تایید شد و موجودی انبار کسر گردید.', 'success');
      setTimeout(() => location.reload(), 800);
    } else {
      showToast(data.detail || 'خطا در تایید سفارش', 'danger');
    }
  } catch (err) {
    showToast('خطا در برقراری ارتباط', 'danger');
  }
}

// 1-Click Reject Receipt from Web
async function rejectOrder(orderId) {
  const reason = prompt('لطفاً علت رد فیش را وارد کنید:', 'عدم احراز واریز یا فیش نامعتبر');
  if (reason === null) return;

  try {
    const res = await fetch(`/admin/api/orders/${orderId}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: reason })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast('سفارش رد شد و به مشتری اطلاع داده شد.', 'warning');
      setTimeout(() => location.reload(), 800);
    } else {
      showToast(data.detail || 'خطا در رد سفارش', 'danger');
    }
  } catch (err) {
    showToast('خطا در ارتباط', 'danger');
  }
}

// Auto-create or force-recreate Supergroup topics trigger
async function triggerCreateTopics(force = false) {
  const confirmMsg = force
    ? 'آیا مایل به بازسازی اجباری و ساخت مجدد تاپیک‌های شش‌گانه در سوپرگروه تلگرام هستید؟\n(شناسه‌های جدید در پنل ثبت خواهند شد)'
    : 'آیا مایل به بررسی سلامت و ساخت خودکار تاپیک‌های مورد نیاز در سوپرگروه هستید؟';
  if (!confirm(confirmMsg)) return;

  showToast('در حال بررسی و ایجاد تاپیک‌ها در تلگرام...', 'info');

  try {
    const url = force ? '/admin/api/create-topics?force=1' : '/admin/api/create-topics';
    const res = await fetch(url, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message || 'تاپیک‌های سوپرگروه با موفقیت بررسی و تنظیم شدند.', 'success');
      setTimeout(() => location.reload(), 1000);
    } else {
      showToast(data.detail || 'خطا در ساخت تاپیک‌ها', 'danger');
    }
  } catch (err) {
    showToast('خطا در برقراری ارتباط با سرور', 'danger');
  }
}

// Manual database or full backup trigger
async function triggerManualBackup(type = 'db') {
  const typeText = type === 'full' ? 'کامل سیستم (دیتابیس + کلیه تصاویر و لوگوها)' : 'پایگاه داده';
  if (!confirm(`آیا مایل به تهیه و ارسال نسخه پشتیبان ${typeText} به سوپرگروه تلگرام هستید؟`)) return;

  showToast(`در حال تهیه فایل پشتیبان ${typeText} و ارسال به تلگرام...`, 'primary');
  try {
    const res = await fetch(`/admin/api/backup?type=${type}`, { method: 'POST' });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(`فایل پشتیبان ${typeText} با موفقیت به تلگرام ارسال گردید. 💾`, 'success');
    } else {
      showToast(data.detail || 'خطا در ارسال نسخه پشتیبان', 'danger');
    }
  } catch (err) {
    showToast('خطا در برقراری ارتباط با سرور', 'danger');
  }
}

// Mobile Sidebar Toggle
function toggleSidebar() {
  const sidebar = document.querySelector('.sidebar');
  const overlay = document.getElementById('sidebar-overlay');
  if (!sidebar) return;
  const isOpen = sidebar.classList.toggle('open');
  if (overlay) {
    if (isOpen) {
      overlay.classList.add('active');
      document.body.style.overflow = 'hidden';
    } else {
      overlay.classList.remove('active');
      document.body.style.overflow = '';
    }
  }
}

// Close sidebar on Escape key
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    const sidebar = document.querySelector('.sidebar.open');
    if (sidebar) toggleSidebar();
  }
});

// Backup restore handler
async function handleRestoreSubmit(e) {
  e.preventDefault();
  const fileInput = document.getElementById('restore-file-input');
  if (!fileInput || !fileInput.files || fileInput.files.length === 0) {
    showToast('لطفاً ابتدا فایل پشتیبان را انتخاب کنید.', 'warning');
    return;
  }

  const file = fileInput.files[0];
  const restoreEnvChecked = document.getElementById('restore-env-checkbox')?.checked;

  let warningMsg = `⚠️ هشدار مهم:\n\nآیا از بازیابی فایل «${file.name}» اطمینان دارید؟\nکلیه اطلاعات فعلی فروشگاه با اطلاعات این فایل جایگزین خواهند شد.\n`;
  if (restoreEnvChecked) {
    warningMsg += `\nتوجه: فایل تنظیمات سرور (.env) نیز بازگردانی خواهد شد!`;
  }
  warningMsg += `\n(یک نسخه پشتیبان اضطراری خودکار پیش از بازیابی ایجاد می‌شود)`;

  if (!confirm(warningMsg)) {
    return;
  }

  const btn = document.getElementById('restore-submit-btn');
  const originalHtml = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = '<span>⏳</span><span>در حال بازیابی اطلاعات...</span>';
  }

  showToast('در حال بارگذاری و بازیابی اطلاعات... لطفاً صبور باشید.', 'primary');

  const formData = new FormData();
  formData.append('backup_file', file);
  if (restoreEnvChecked) {
    formData.append('restore_env', 'true');
  }

  try {
    const res = await fetch('/admin/backup/restore', {
      method: 'POST',
      body: formData
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast('بازیابی با موفقیت انجام شد! صفحه در حال تازه‌سازی است... 🎉', 'success');
      setTimeout(() => {
        window.location.reload();
      }, 1500);
    } else {
      showToast(data.detail || 'خطا در بازیابی نسخه پشتیبان', 'danger');
      if (btn) {
        btn.disabled = false;
        btn.innerHTML = originalHtml;
      }
    }
  } catch (err) {
    showToast('خطا در برقراری ارتباط با سرور: ' + err.message, 'danger');
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = originalHtml;
    }
  }
}
