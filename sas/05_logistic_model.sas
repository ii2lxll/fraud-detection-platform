/*=====================================================================
  05_logistic_model.sas
  The first fraud model: logistic regression with Firth's correction,
  trained on old data and judged on newer data it has never seen.

  Samples (time-based: the model is always judged on the FUTURE, as in production)
    BURN_IN     days 1-7: left out. History-based features such as "new payee" are
                meaningless while customers' history is still empty (cold start).
    TRAIN       days 8-40: the model learns from these
    VALIDATION  the next 20 days (30-49 days before the end): out of time, labels mature
    RECENT      the last 30 days: scored, NOT used to judge the model (labels not mature)

  Why Firth's correction?
    Fraud is rare, and in training no genuine payment comes from an unknown device:
    that feature SEPARATES fraud perfectly. Ordinary maximum likelihood then sends its
    coefficient to infinity. Firth's penalised likelihood keeps it finite and is the
    standard method for rare events.

  How the model is judged
    The investigation team can review a limited number of alerts per day, so the model
    is measured at fixed ALERT BUDGETS: the highest-scoring transactions become alerts.
    It must beat the rules baseline (04_rules_baseline.sas) on the same transactions.

  Parallel run: python/model_reference.py fits the same model. Its comparison with
    reports/model_coefficients_sas.csv and reports/model_results_sas.csv must match.

  Run 00_setup.sas, 03_features.sas and 04_rules_baseline.sas first.
=====================================================================*/

%let burn_in_days    = 7;
%let validation_from = 50;     /* VALIDATION: days_to_data_end from 30 up to (not incl.) 50 */
%let maturity_days   = 30;
%let operating_point = 25;     /* alerts per day the bank would run the model at            */

%let predictors = is_card f_new_payee f_new_merchant f_unknown_device f_high_risk_merchant
                  f_foreign_high_risk f_night f_log_amount_to_avg f_drain f_txns_1h f_senior;


/*---------------------------------------------------------------- 0. stop early if an input is missing
  Without this, a missing table makes every later step run on nothing and export empty files. */
%macro require(table, program);
    %if %sysfunc(libref(fraud)) ne 0 %then %do;
        %put ERROR: The FRAUD library is not assigned. Run 00_setup.sas first (once per SAS session).;
        %abort cancel;
    %end;
    %if not %sysfunc(exist(&table)) %then %do;
        %put ERROR: &table does not exist. Run &program first, then run this program again.;
        %abort cancel;
    %end;
%mend require;
%require(fraud.txn_features, 03_features.sas)
%require(fraud.rule_flags, the NEW 04_rules_baseline.sas)


/*---------------------------------------------------------------- 1. model data */
proc sql noprint;
    /* format=8. stores the date as a number (e.g. 23893), not as text like 01JUN2026 */
    select min(calendar_date) format=8. into :first_day trimmed from fraud.dim_date;
quit;

data work.model_data;
    merge fraud.txn_features (in=in_features where=(in_scope = 1 and status = 'SUCCESS'))
          fraud.rule_flags   (keep=txn_id any_rule);
    by txn_id;
    if in_features;

    day_number = datepart(txn_timestamp) - &first_day + 1;     /* 1 = first day of the data */
    length sample $10;
    if      days_to_data_end < &maturity_days   then sample = 'RECENT';
    else if days_to_data_end < &validation_from then sample = 'VALIDATION';
    else if day_number <= &burn_in_days         then sample = 'BURN_IN';
    else                                             sample = 'TRAIN';

    /* model inputs: flags are 0/1 (missing counts as 0); skewed values are capped and logged */
    is_card              = (txn_type = 'CARD_PURCHASE');
    f_new_payee          = (new_payee = 1);
    f_new_merchant       = (new_merchant = 1);
    f_unknown_device     = (device_known = 0);
    f_high_risk_merchant = (merchant_risk_tier = 'HIGH');
    f_foreign_high_risk  = (merchant_risk_tier = 'HIGH' and merchant_is_foreign = 1);
    f_night              = (is_night = 1);
    f_log_amount_to_avg  = log(1 + min(coalesce(amount_to_avg, 1), 50));   /* MIN ignores missing: coalesce first */
    f_drain              = min(coalesce(drain_ratio, 0), 1);
    f_txns_1h            = min(txns_prev_1h, 10);
    f_senior             = (age >= 65);                        /* a missing age is not >= 65 */
run;

title "Model samples";
proc freq data=work.model_data;
    tables sample * fraud_label / norow nocol nopercent;
run;

/* keep the model data for the challenger models (06_tree_model.sas) */
data fraud.model_data;
    set work.model_data;
run;


/*---------------------------------------------------------------- 2. fit on TRAIN, score everything */
ods pdf file="&reports/model_report.pdf" style=journal startpage=no;

/* Starting values for the search (INEST=).
   In training, EVERY transaction from an unknown device is fraud. From the usual start (all coefficients 0),
   Newton's first step moves that coefficient by hundreds; PROC LOGISTIC then finds the information matrix
   singular and silently sets the coefficient to 0, which throws away the strongest fraud signal.
   So f_unknown_device starts at its own Firth estimate (the log odds ratio with 0.5 added to each cell),
   the intercept at the overall fraud rate, and everything else at 0. Python starts from the same values. */
proc sql noprint;
    select log(mean(fraud_label) / (1 - mean(fraud_label)))                                format=best32.,
           log((sum(f_unknown_device * fraud_label) + 0.5)
               / (sum(f_unknown_device * (1 - fraud_label)) + 0.5))
         - log((sum((1 - f_unknown_device) * fraud_label) + 0.5)
               / (sum((1 - f_unknown_device) * (1 - fraud_label)) + 0.5))                  format=best32.
      into :start_intercept trimmed, :start_unknown_device trimmed
    from work.model_data
    where sample = 'TRAIN';
quit;

data work.start_values;
    length _type_ $8;
    _type_ = 'PARMS';
    Intercept = &start_intercept;
    array b{*} &predictors;
    do i = 1 to dim(b);
        b{i} = 0;
    end;
    f_unknown_device = &start_unknown_device;
    drop i;
run;

title "Logistic regression with Firth's correction (trained on TRAIN only)";
ods output ParameterEstimates=work.coefficients;
proc logistic data=work.model_data (where=(sample = 'TRAIN')) inest=work.start_values;
    model fraud_label(event='1') = &predictors / firth maxiter=200 xconv=1e-8;   /* converge on tiny coefficient changes, as in Python */
    score data=work.model_data out=work.scored;
run;


/*---------------------------------------------------------------- 3. judge it on VALIDATION */
data work.validation;
    set work.scored;
    where sample = 'VALIDATION';
    p_fraud = p_1;
    keep txn_id date_key amount fraud_label any_rule p_fraud;
run;

/* AUC from ranks: (sum of fraud ranks - n1(n1+1)/2) / (n1 * n0), ties get their average rank */
proc rank data=work.validation out=work.validation_ranked ties=mean;
    var p_fraud;
    ranks p_rank;
run;

proc sql noprint;
    select (sum(p_rank * fraud_label) - sum(fraud_label) * (sum(fraud_label) + 1) / 2)
           / (sum(fraud_label) * sum(1 - fraud_label)) format=best32.
      into :validation_auc trimmed
    from work.validation_ranked;

    create table work.v_totals as
    select count(distinct date_key)  as eval_days,
           sum(fraud_label)          as eval_fraud,
           sum(fraud_label * amount) as eval_fraud_amount
    from work.validation;

    select eval_days, eval_fraud into :eval_days trimmed, :eval_fraud trimmed from work.v_totals;
    select sum(any_rule) into :rule_alerts trimmed from work.validation;
quit;

/* highest score first; ties broken by txn_id (exactly as in Python) */
proc sort data=work.validation out=work.v_ranked;
    by descending p_fraud txn_id;
run;
data work.v_ranked;
    set work.v_ranked;
    score_rank = _n_;
run;

%macro evaluate(approach, alerted);
    select "&approach"                                           as approach length=40,
           sum(&alerted)                                         as alerts,
           calculated alerts / max(t.eval_days)                  as alerts_per_day,
           sum((&alerted) * v.fraud_label)                       as fraud_caught,
           calculated fraud_caught / calculated alerts           as precision,
           calculated fraud_caught / max(t.eval_fraud)           as recall,
           sum((&alerted) * v.fraud_label * v.amount) / max(t.eval_fraud_amount) as value_detection
    from work.v_ranked as v, work.v_totals as t
%mend evaluate;

/* No "=" inside the macro arguments: SAS would read "name = value" as a keyword parameter.
   any_rule is already 0/1, and LE means "less than or equal to". */
proc sql;
    create table work.model_results as
    %evaluate(rules (any_rule),       v.any_rule)
    union all
    %evaluate(model at rules volume,  v.score_rank le &rule_alerts)
    union all
    %evaluate(model at 10 alerts/day, v.score_rank le %eval(10 * &eval_days))
    union all
    %evaluate(model at 25 alerts/day, v.score_rank le %eval(25 * &eval_days))
    union all
    %evaluate(model at 50 alerts/day, v.score_rank le %eval(50 * &eval_days))
    ;
quit;

title "Validation (out of time, never seen in training): rules vs model";
title2 "Validation AUC = %sysfunc(putn(&validation_auc, 6.4))";
proc print data=work.model_results noobs label;
    format alerts fraud_caught comma8. alerts_per_day 8.1 precision recall value_detection percent9.1;
    label alerts_per_day = "Alerts per day" fraud_caught = "Fraud caught" value_detection = "Fraud value caught";
run;
title2;


/*---------------------------------------------------------------- 4. the operating point against the targets */
data work.target_check;
    set work.model_results (where=(approach = "model at &operating_point alerts/day"));
    length target $48 actual $16 result $4;
    target = 'Fraud detection rate (recall) at least 70%';
    actual = put(recall, percent9.1);          result = ifc(recall >= 0.70, 'PASS', 'FAIL');          output;
    target = 'Value detection rate at least 80%';
    actual = put(value_detection, percent9.1); result = ifc(value_detection >= 0.80, 'PASS', 'FAIL'); output;
    target = 'Alert precision at least 10%';
    actual = put(precision, percent9.1);       result = ifc(precision >= 0.10, 'PASS', 'FAIL');       output;
    target = 'At most 50 alerts per day';
    actual = put(alerts_per_day, 8.1);         result = ifc(alerts_per_day <= 50, 'PASS', 'FAIL');    output;
    target = 'At most 10 false alerts per fraud caught';
    false_per_fraud = (alerts - fraud_caught) / fraud_caught;
    actual = put(false_per_fraud, 8.1);        result = ifc(false_per_fraud <= 10, 'PASS', 'FAIL');   output;
    keep target actual result;
run;

title "Model at &operating_point alerts per day against the business targets";
proc print data=work.target_check noobs;
run;


/*---------------------------------------------------------------- 5. capture curve: how much fraud per alert budget? */
data work.capture;
    set work.v_ranked end=last;
    cum_fraud + fraud_label;
    if mod(score_rank, &eval_days) = 0 and score_rank <= 50 * &eval_days then do;
        alerts_per_day = score_rank / &eval_days;
        model_recall   = cum_fraud / &eval_fraud;
        output;
    end;
    keep alerts_per_day model_recall;
run;

data work.rules_point;
    set work.model_results (where=(approach = 'rules (any_rule)'));
    rules_per_day = alerts_per_day;
    rules_recall  = recall;
    keep rules_per_day rules_recall;
run;

data work.capture_plot;
    set work.capture work.rules_point;
run;

title "Share of fraud caught for each alert budget (validation period)";
proc sgplot data=work.capture_plot;
    series  x=alerts_per_day y=model_recall / lineattrs=(color=cx2F5D8C thickness=2) legendlabel="Model";
    scatter x=rules_per_day  y=rules_recall / markerattrs=(symbol=diamondfilled size=12 color=cxC0504D)
                                              legendlabel="Current rules";
    xaxis label="Alerts per day" min=0 max=50 grid;
    yaxis label="Share of confirmed fraud caught (recall)" min=0 max=1 grid;
run;

title;
ods pdf close;


/*---------------------------------------------------------------- 6. save scores and export for the parallel run */
data fraud.model_scores;
    set work.scored;
    p_fraud     = p_1;
    fraud_score = round(1000 * p_1);           /* 0-1000, higher = riskier: easier for people to read */
    keep txn_id sample p_fraud fraud_score fraud_label;
run;

data work.coefficients_export;
    set work.coefficients;
    format estimate best32.;
    keep variable estimate;
run;
proc export data=work.coefficients_export outfile="&reports/model_coefficients_sas.csv" dbms=csv replace;
run;

data work.results_export;
    set work.model_results (keep=approach alerts fraud_caught) end=last;
    value = .;
    output;
    if last then do;
        approach = 'validation AUC'; alerts = .; fraud_caught = .; value = &validation_auc;
        output;
    end;
    format value best32.;
run;
proc export data=work.results_export outfile="&reports/model_results_sas.csv" dbms=csv replace;
run;

%put NOTE: Model saved. Validation AUC = &validation_auc. Scores in FRAUD.MODEL_SCORES, report in &reports/model_report.pdf;
