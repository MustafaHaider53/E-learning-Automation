"""Centralized selectors for eLearning Quran teacher portal."""

# --- Login page ---
LOGIN_USERNAME = "input#txtUserName"
LOGIN_PASSWORD = "input#txtPwd"
LOGIN_SUBMIT = "input#btnLogin"

# --- Navigation ---
MENU_STUDENT_LIST = "span.ant-menu-title-content:has-text('My Student(s) List')"
FRAME_STUDENT_MANAGER = "#frame1"

# --- Student Manager (Inside iframe #frame1) ---
STUDENT_BUTTON = "button#arr_container{its}"
STUDENT_CONTAINER = "div:has(> button#arr_container{its})"
EVALUATION_COMPLETED_DOT = "div.status div[title*='Evaluation Completed']"
NO_CLASS_CONTAINER = "div#left_container{its}"
NO_CLASS_CANCEL = "div#left_container{its} button.cancel"
ALPHABET_ALL_BTN = "div.alphabox:has-text('ALL')"

# --- Attendance Section ---
BTN_PRESENT = "button.custom-btn[value='Present']"
BTN_ABSENT = "button.custom-btn[value='Absent']"
BTN_HOLIDAY = "button.custom-btn[value='holiday']"
BTN_UZUR = "button.custom-btn[value='uzur']"
FIRST_TIME_BANNER = "div:has-text('evaluating this student for the first time')"

# --- Murajaah Section ---
MURAJAAH_JUZ_LABEL = "label[for='{juz}']"
MURAJAAH_RATE_STAR = "label[for='rate-{mark}{juz}']"
MURAJAAH_SUBMIT = "button#button_murajahSubmit"
MURAJAAH_SKIP = "div.juz-selection-container ~ div button:has-text('Skip')"

# --- Jadeed Section ---
PREVIOUS_HIFZ_HEADER = "div:has-text('Previous Hifz Entered')"
JADEED_SURAH_SELECTED = ".surat-ayyat-container .number_wrapper:nth-of-type(1) .number-selected.selected span"
JADEED_SURAH_UP = ".surat-ayyat-container .number_wrapper:nth-of-type(1) .up-arrow-container"
JADEED_SURAH_DOWN = ".surat-ayyat-container .number_wrapper:nth-of-type(1) .down-arrow-container"

JADEED_AYAH_SELECTED = ".surat-ayyat-container .number_wrapper:nth-of-type(2) .number-selected.selected span"
JADEED_AYAH_UP = ".surat-ayyat-container .number_wrapper:nth-of-type(2) .up-arrow-container"
JADEED_AYAH_DOWN = ".surat-ayyat-container .number_wrapper:nth-of-type(2) .down-arrow-container"

JADEED_RATE_STAR = "label[for='rate-{mark}']"
JADEED_SUBMIT = "button.custom-btn:has-text('Submit')"
JADEED_SKIP = "button.custom-btn:has-text('Skip')"

# --- SweetAlert popups ---
SWAL_MODAL = ".swal-modal"
SWAL_TITLE = ".swal-title"
SWAL_TEXT = ".swal-text"
SWAL_CONFIRM = "button.swal-button--confirm"
