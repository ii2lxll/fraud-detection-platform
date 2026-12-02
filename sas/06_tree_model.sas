/*=====================================================================
  06_tree_model.sas
  Challenger model 1: a decision tree (PROC HPSPLIT), trained and judged on
  exactly the same samples and inputs as the logistic model (05).

  Why a depth limit instead of pruning?
    HPSPLIT prunes by misclassification. With 0.1% fraud, a tree that says
    "never fraud" is 99.9% accurate, so pruning would cut the tree back to
    nothing. A maximum depth and a minimum leaf size control overfitting instead.

  Why minleafsize=10 and not 50?
    With 50, the tree never used f_unknown_device, the strongest signal in the
    logistic model. In TRAIN there are only 46 unknown-device transactions, all
    of them fraud (35% of training fraud), so a leaf for them broke the 50 minimum.
    The minimum leaf size must be smaller than the rarest pattern the tree should find.
    Section 2 (PROC FREQ) shows the counts.

  Result (validation, out of time)
    The tree loses to the logistic model at every alert budget: 78 vs 87 frauds
    caught at 25 alerts/day, AUC 0.942 vs 0.986. Two reasons: it overfits (training
    AUC 0.992 drops to 0.942), and it gives only 13 distinct scores against 72,715,
    so it cannot rank transactions inside a leaf. Logistic stays the champion.

  No Python parallel run for the tree: HPSPLIT and scikit-learn break split ties
  differently, so exact agreement is not expected. The evaluation code is checked
  instead: its logistic rows must reproduce 05 exactly (87 at 25 alerts/day).

  Run 00_setup.sas and 05_logistic_model.sas first.
=====================================================================*/

%let predictors = is_card f_new_payee f_new_merchant f_unknown_device f_high_risk_merchant
                  f_foreign_high_risk f_night f_log_amount_to_avg f_drain f_txns_1h f_senior;
%let tree_code  = %sysfunc(pathname(work))/tree_score.sas;   /* generated scoring code */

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
%require(fraud.model_data, 05_logistic_model.sas)
%require(fraud.model_scores, 05_logistic_model.sas)


/*---------------------------------------------------------------- 1. grow the tree on TRAIN */
title "Decision tree (trained on TRAIN only)";
proc hpsplit data=fraud.model_data (where=(sample = 'TRAIN'))
             seed=2026 maxdepth=6 minleafsize=10;
    class fraud_label;
    model fraud_label(event='1') = &predictors;
    grow entropy;
    prune none;
    code file="&tree_code";
run;
title;


/*---------------------------------------------------------------- 2. why minleafsize=10: unknown-device counts */
title "Unknown-device transactions in TRAIN";
proc freq data=fraud.model_data;
    where sample = 'TRAIN';
    tables f_unknown_device * fraud_label / norow nocol nopercent;
run;
title;


/*---------------------------------------------------------------- 3. score VALIDATION with both models */
data work.validation;
    merge fraud.model_data   (in=in_valid where=(sample = 'VALIDATION'))
          fraud.model_scores (keep=txn_id p_fraud rename=(p_fraud=p_logistic));
    by txn_id;
    if in_valid;
    %include "&tree_code";                  /* the tree written by HPSPLIT's CODE statement */
    p_tree = P_fraud_label1;                /* the tree's probability of fraud */
    keep txn_id date_key amount fraud_label p_logistic p_tree;
run;

proc sql noprint;
    select count(distinct date_key), sum(fraud_label), sum(fraud_label * amount)
      into :eval_days trimmed, :eval_fraud trimmed, :eval_fraud_amount trimmed
    from work.validation;
quit;


/*---------------------------------------------------------------- 4. judge one model: AUC and fraud caught per alert budget */
%macro judge(score, label);
    /* AUC from ranks, ties get their average rank (as in 05) */
    proc rank data=work.validation out=work.ranked ties=mean;
        var &score;
        ranks r;
    run;
    proc sql noprint;
        select (sum(r * fraud_label) - sum(fraud_label) * (sum(fraud_label) + 1) / 2)
               / (sum(fraud_label) * sum(1 - fraud_label)) format=best32.
          into :auc trimmed
        from work.ranked;
    quit;

    /* highest score first; ties broken by txn_id (as in 05) */
    proc sort data=work.validation out=work.sorted;
        by descending &score txn_id;
    run;

    data work.result_&score;
        set work.sorted end=last;
        length model $20;
        retain model "&label" caught1-caught3 value1-value3 0;
        array budget{3} _temporary_ (10 25 50);
        array caught{3};
        array value{3};
        do i = 1 to 3;
            if _n_ <= budget{i} * &eval_days then do;
                caught{i} = caught{i} + fraud_label;
                value{i}  = value{i}  + fraud_label * amount;
            end;
        end;
        if last then do i = 1 to 3;
            alerts_per_day  = budget{i};
            alerts          = budget{i} * &eval_days;
            fraud_caught    = caught{i};
            precision       = fraud_caught / alerts;
            recall          = fraud_caught / &eval_fraud;
            value_detection = value{i} / &eval_fraud_amount;
            auc             = &auc;
            output;
        end;
        keep model alerts_per_day alerts fraud_caught precision recall value_detection auc;
    run;
%mend judge;

%judge(p_logistic, Logistic)
%judge(p_tree, Decision tree)

data work.comparison;
    set work.result_p_logistic work.result_p_tree;
run;
proc sort data=work.comparison;
    by alerts_per_day model;
run;

title "Validation (out of time, never seen in training): logistic vs decision tree";
proc print data=work.comparison noobs label;
    format alerts fraud_caught comma8. precision recall value_detection percent9.1 auc 6.4;
    label alerts_per_day = "Alerts per day" fraud_caught = "Fraud caught"
          value_detection = "Fraud value caught";
run;

/* A tree gives every transaction in the same leaf the SAME score */
title "How many different scores does each model give?";
proc sql;
    select count(distinct p_logistic) as logistic_scores,
           count(distinct p_tree)     as tree_scores
    from work.validation;
quit;
title;


/*---------------------------------------------------------------- 5. save the comparison */
proc export data=work.comparison outfile="&reports/tree_vs_logistic_sas.csv" dbms=csv replace;
run;

%put NOTE: Tree challenger done. Comparison saved in &reports/tree_vs_logistic_sas.csv;
