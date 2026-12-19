workspace "Diagnose" "C4 model for the Early Development Screening System (Django)." {

    !identifiers hierarchical

    model {
        # --- People ---
        parent = person "Parent" "Authenticated caregiver. Manages child anketa, takes age-gated screenings, views results, follows care calendars."
        guest = person "Guest" "Anonymous caregiver. Takes a screening without an account; may share result with specialists after contact anketa."
        specialist = person "Specialist" "Clinician / staff. Triages priority queue, claims care cases, assigns exercises, exports case PDFs."
        admin = person "Admin" "Django staff/superuser. Maintains survey catalog, norms, sessions via /admin/."

        # --- Software systems ---
        diagnose = softwaresystem "Diagnose" "Early development screening and monitoring: KID, RCDI, M-CHAT, ЕЖС; specialist queue; care & exercises." {

            browser = container "Web Browser" "Renders HTML/CSS/JS UI; sends HTTPS form/page requests; holds session cookie; sends Metrika beacons." "HTML / CSS / JS"

            webApp = container "Web Application" "Django 5.1 monolith (accounts, children, surveys, config). Server-rendered HTML, session auth, WhiteNoise static." "Python / Django / Gunicorn / WSGI" {

                # --- Components (C4 L3) ---
                authComp = component "Auth Module" "Email login, register, password reset; User roles parent | specialist | admin." "accounts/"
                profilesComp = component "Parent Profiles" "ChildProfile anketa CRUD, parent dashboard, retest entry points." "children/"
                surveyComp = component "Survey Lifecycle" "Home, survey start/page/result, guest share, consent to specialist." "surveys/views.py, urls.py"
                scoringComp = component "Scoring Engine" "KID / RCDI / M-CHAT / ЕЖС scoring against norms and rules." "kid_scoring, rcdi_scoring, mchat_scoring, ejs_result, scoring_utils"
                resultsComp = component "Results & Reporting" "Result panels, optional LLM parent summary, PDF reports, retest reminders." "result_display, parent_llm_summary, pdf_reports, reminders"
                queueComp = component "Queue Triage" "Rule-based routes (active/review/speech/normal), clusters, dashboard, manual ChildQueueState overrides." "queue_policy, queue_dashboard, queue_state, queue_intake, queue_recovery, clustering"
                careComp = component "Care & Exercises" "CareCase claim, exercise assignments/days, parent calendar & feedback." "care.py, care_views.py"
                catalogComp = component "Survey Catalog & Admin" "SurveyType, Question, norms; Django admin configuration." "models.py, admin.py"
            }

            pdfLib = container "PDF Renderer" "In-process HTML→PDF for parent and specialist reports." "xhtml2pdf / reportlab"
        }

        database = softwaresystem "Database" "Persistent store: SQLite (Diagnose_db.db) locally or PostgreSQL via DATABASE_URL." "External"
        gigachat = softwaresystem "Sber GigaChat" "Optional LLM API for short parent-facing KID/RCDI explanations." "External"
        emailSys = softwaresystem "Email" "Password-reset delivery (console backend in dev; SMTP reserved for reminders)." "External"
        googleForms = softwaresystem "Google Forms" "Parent/guest feedback form linked from UI." "External"
        metrika = softwaresystem "Yandex Metrika" "Analytics / Webvisor on selected public pages." "External"

        # --- People → Diagnose ---
        parent -> diagnose "Takes surveys, manages profiles, views results & care calendar" "HTTPS"
        guest -> diagnose "Takes anonymous surveys, optionally shares with specialists" "HTTPS"
        specialist -> diagnose "Triage queue, claim cases, assign exercises, export PDFs" "HTTPS"
        admin -> diagnose "Maintains catalog, norms, sessions" "HTTPS"

        # --- Diagnose → externals ---
        diagnose -> database "Reads and writes domain data" "SQL"
        diagnose -> gigachat "Optional parent result summaries" "HTTPS / OAuth"
        diagnose -> emailSys "Password reset (reminders planned)" "SMTP / console"
        diagnose -> googleForms "Opens feedback form" "HTTPS"
        diagnose -> metrika "Public-page analytics beacons" "HTTPS"

        # --- Container-level ---
        parent -> diagnose.browser "Uses UI in browser"
        guest -> diagnose.browser "Uses UI in browser"
        specialist -> diagnose.browser "Uses UI in browser"
        admin -> diagnose.browser "Uses UI in browser"

        diagnose.browser -> diagnose.webApp "HTTPS requests / HTML responses" "HTTPS / session"
        diagnose.browser -> metrika "Analytics beacons" "HTTPS"
        diagnose.browser -> googleForms "Opens feedback form" "HTTPS"

        diagnose.webApp -> database "ORM persistence" "SQL"
        diagnose.webApp -> gigachat "Chat completions via gigachat.py" "HTTPS"
        diagnose.webApp -> emailSys "Password reset emails" "SMTP / console"
        diagnose.webApp -> diagnose.pdfLib "Renders report HTML to PDF" "in-process"

        # --- Component-level ---
        parent -> diagnose.webApp.authComp "Registers / logs in"
        parent -> diagnose.webApp.profilesComp "Manages ChildProfile"
        parent -> diagnose.webApp.surveyComp "Starts and completes surveys"
        parent -> diagnose.webApp.careComp "Views calendar, sends exercise feedback"
        guest -> diagnose.webApp.surveyComp "Anonymous screening + guest share"
        specialist -> diagnose.webApp.queueComp "Dashboard, clusters, screenings, overrides"
        specialist -> diagnose.webApp.careComp "Claims cases, assigns exercises"
        specialist -> diagnose.webApp.resultsComp "Case detail panels & case PDF"
        admin -> diagnose.webApp.catalogComp "CRUD via Django admin"

        diagnose.webApp.authComp -> database "User accounts"
        diagnose.webApp.profilesComp -> database "ChildProfile / legacy Child"
        diagnose.webApp.surveyComp -> diagnose.webApp.scoringComp "Score on completion"
        diagnose.webApp.surveyComp -> database "SurveySession, Answer"
        diagnose.webApp.scoringComp -> diagnose.webApp.catalogComp "Norms & questions"
        diagnose.webApp.scoringComp -> database "Persists scores / statuses"
        diagnose.webApp.surveyComp -> diagnose.webApp.resultsComp "Show result / PDF / share"
        diagnose.webApp.resultsComp -> gigachat "get_or_create_parent_llm_summary"
        diagnose.webApp.resultsComp -> diagnose.pdfLib "build_full_pdf_context → render_pdf"
        diagnose.webApp.resultsComp -> database "Reminders, LLM cache, consent"
        diagnose.webApp.surveyComp -> diagnose.webApp.queueComp "share_screening / queue_intake"
        diagnose.webApp.queueComp -> database "ChildQueueState, QueueStateEvent, sessions"
        diagnose.webApp.careComp -> database "CareCase, ExerciseAssignment, ExerciseDay"
        diagnose.webApp.catalogComp -> database "Survey catalog & norms"
    }

    views {
        systemContext diagnose "SystemContext" {
            include *
            autoLayout lr
            description "C4 Level 1 — Who uses Diagnose and which external systems it depends on."
        }

        container diagnose "Containers" {
            include *
            autoLayout lr
            description "C4 Level 2 — Deployable / runtime units inside Diagnose."
        }

        component diagnose.webApp "WebAppComponents" {
            include *
            autoLayout tb
            description "C4 Level 3 — Important modules inside the Django web application."
        }

        styles {
            element "Person" {
                shape person
                background #08427b
                color #ffffff
            }
            element "Software System" {
                background #1168bd
                color #ffffff
            }
            element "Container" {
                background #438dd5
                color #ffffff
            }
            element "Component" {
                background #85bbf0
                color #000000
            }
            element "External" {
                background #999999
                color #ffffff
            }
        }
    }
}
