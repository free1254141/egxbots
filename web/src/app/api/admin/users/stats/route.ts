import { NextRequest, NextResponse } from "next/server";
import { getSupabaseClient } from "@/lib/supabase/route-data";
import { requireAdmin } from "@/lib/admin-auth";
import { buildUserAnalytics } from "@/lib/admin/user-analytics";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

export async function GET(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    const supabase = getSupabaseClient();
    const now = new Date();
    const snapshotAt = now.toISOString();
    const oneEightyDaysAgo = new Date(now.getTime() - 180 * 24 * 60 * 60 * 1000).toISOString();

    const [
      profilesRes,
      subscriptionsRes,
      botSubsRes,
      eventsRes,
      chatMessagesRes,
      chatSessionsRes,
      paymentsRes,
      kashierRes,
      positionsRes,
      egx30Res,
      scanResultsRes,
      trialsRes,
      chatFeedbackRes,
    ] = await Promise.all([
      supabase.from("profiles").select("id,language,telegram_chat_id,whatsapp_number,notification_channel,display_name,username,created_at", { count: "exact" }).range(0, 999),
      supabase.from("subscriptions").select("user_id,plan_id,status,current_period_end,created_at"),
      supabase.from("bot_subscriptions").select("service_type,notifications_enabled"),
      supabase.from("user_activity_events").select("id,user_id,event_name,path,created_at", { count: "exact" }).gte("created_at", oneEightyDaysAgo).lte("created_at", snapshotAt).order("created_at", { ascending: false }).order("id", { ascending: false }).range(0, 999),
      supabase.from("ai_chat_messages").select("id,user_id,role,created_at", { count: "exact" }).gte("created_at", oneEightyDaysAgo).lte("created_at", snapshotAt).order("created_at", { ascending: false }).order("id", { ascending: false }).range(0, 999),
      supabase.from("ai_chat_sessions").select("id,user_id,created_at,updated_at").limit(100000),
      supabase.from("local_payment_orders").select("id,user_id,plan_id,amount_egp,status,provider,payment_review_status,customer_note,created_at").order("created_at", { ascending: false }).limit(500),
      supabase.from("kashier_payments").select("id,order_ref,user_id,amount_paid,status,created_at").order("created_at", { ascending: false }).limit(500),
      supabase.from("positions").select("user_id,symbol,status").eq("status", "open").limit(10000),
      supabase.from("stock_prices").select("date,close").eq("symbol", "EGX30").order("date", { ascending: true }).limit(1000),
      supabase.from("scan_results").select("id,created_at").limit(50000),
      supabase.from("subscription_trials").select("user_id,started_at,expires_at").limit(5000),
      supabase.from("chat_feedback").select("id,feedback_type,rating,reason,comment,user_id,telegram_user_id,channel,created_at").gte("created_at", oneEightyDaysAgo).order("created_at", { ascending: false }).limit(5000),
    ]);

    if (profilesRes.error) return NextResponse.json({ detail: profilesRes.error.message }, { status: 500 });
    const allProfiles = profilesRes.data || [];
    const totalProfileCount = profilesRes.count ?? allProfiles.length;
    for (let offset = allProfiles.length; offset < totalProfileCount; offset += 1000) {
      const pageRes = await supabase
        .from("profiles")
        .select("id,language,telegram_chat_id,whatsapp_number,notification_channel,display_name,username,created_at")
        .range(offset, Math.min(offset + 999, totalProfileCount - 1));
      if (pageRes.error) return NextResponse.json({ detail: pageRes.error.message }, { status: 500 });
      allProfiles.push(...(pageRes.data || []));
    }
    const subscriptions = subscriptionsRes.data || [];
    const botSubs = botSubsRes.data || [];
    const events = eventsRes.error ? [] : [...(eventsRes.data || [])];
    const chatMessages = chatMessagesRes.error ? [] : [...(chatMessagesRes.data || [])];
    let eventsComplete = !eventsRes.error;
    let chatMessagesComplete = !chatMessagesRes.error;
    if (!eventsRes.error) {
      for (let offset = events.length; offset < (eventsRes.count ?? events.length); offset += 1000) {
        const pageRes = await supabase
          .from("user_activity_events")
          .select("id,user_id,event_name,path,created_at")
          .gte("created_at", oneEightyDaysAgo)
          .lte("created_at", snapshotAt)
          .order("created_at", { ascending: false })
          .order("id", { ascending: false })
          .range(offset, Math.min(offset + 999, (eventsRes.count ?? events.length) - 1));
        if (pageRes.error) {
          eventsComplete = false;
          break;
        }
        events.push(...(pageRes.data || []));
      }
    }
    if (!chatMessagesRes.error) {
      for (let offset = chatMessages.length; offset < (chatMessagesRes.count ?? chatMessages.length); offset += 1000) {
        const pageRes = await supabase
          .from("ai_chat_messages")
          .select("id,user_id,role,created_at")
          .gte("created_at", oneEightyDaysAgo)
          .lte("created_at", snapshotAt)
          .order("created_at", { ascending: false })
          .order("id", { ascending: false })
          .range(offset, Math.min(offset + 999, (chatMessagesRes.count ?? chatMessages.length) - 1));
        if (pageRes.error) {
          chatMessagesComplete = false;
          break;
        }
        chatMessages.push(...(pageRes.data || []));
      }
    }
    const chatSessions = chatSessionsRes.error ? [] : (chatSessionsRes.data || []);
    const paymentOrders = paymentsRes.error ? [] : (paymentsRes.data || []);
    const kashierPayments = kashierRes.error ? [] : (kashierRes.data || []);
    const positions = positionsRes.error ? [] : (positionsRes.data || []);
    const trialRows = trialsRes.error ? [] : (trialsRes.data || []);

    let emailDomains: Record<string, number> = {};
    const adminUserIds = new Set<string>();
    const ADMIN_EMAILS = new Set([
      "acursour@gmail.com",
      "weeessd57@gmail.com",
      "weeeessd57@gmail.com",
      "weeasd57@gmail.com",
      "weeeenew@gmail.com",
      "weessd57@gmail.com",
      "user@gmail.com",
    ]);

    const userEmailMap = new Map<string, string>();
    const userNameMap = new Map<string, string>();
    try {
      const authRes = await supabase.auth.admin.listUsers({ page: 1, perPage: 2000 });
      for (const user of authRes.data?.users || []) {
        const email = String(user.email || "").toLowerCase().trim();
        const uid = String(user.id);
        if (email) userEmailMap.set(uid, email);
        const name = user.user_metadata?.full_name || user.user_metadata?.name || user.user_metadata?.display_name || "";
        if (name) userNameMap.set(uid, String(name).trim());

        if (ADMIN_EMAILS.has(email) || user.app_metadata?.role === "admin") {
          adminUserIds.add(uid);
          continue;
        }
        const atIdx = email.indexOf("@");
        if (atIdx > 0) {
          const domain = email.slice(atIdx + 1).toLowerCase();
          emailDomains[domain] = (emailDomains[domain] || 0) + 1;
        }
      }
    } catch { /* auth users unavailable */ }

    // Fallback hardcoded admin IDs to guarantee exclusion even if auth list fails
    adminUserIds.add("ba9c27e8-f62d-452f-8a29-dc77fd092207"); // weeessd57
    adminUserIds.add("f3592b1c-ebe1-4fed-ba36-b92a58568df8"); // weeeenew
    adminUserIds.add("77f317e8-1df4-4cca-933b-bf4d3662c047"); // user@gmail.com

    allProfiles.forEach((p: any) => {
      const uid = String(p.id);
      if (p.display_name && !userNameMap.has(uid)) userNameMap.set(uid, String(p.display_name).trim());
      if (p.username && !userNameMap.has(uid)) userNameMap.set(uid, String(p.username).trim());
    });

    const analytics = buildUserAnalytics({
      profiles: allProfiles,
      totalProfileCount,
      subscriptions,
      events,
      chatMessages,
      chatSessions,
      paymentOrders,
      kashierPayments,
      positions,
      emailDomains,
      excludeUserIds: adminUserIds,
      now,
    });

    // Compute trial metrics (excluding admins)
    const nowMs = now.getTime();
    const activeProSet = new Set<string>();
    subscriptions.forEach((sub: any) => {
      const uid = String(sub.user_id || "");
      if (!uid || adminUserIds.has(uid)) return;
      if (!["pro", "lifetime", "pro_lifetime", "pro_6m", "pro_1y"].includes(String(sub.plan_id || "").toLowerCase())) return;
      if (String(sub.status || "").toLowerCase() !== "active") return;
      if (sub.current_period_end) {
        const end = new Date(String(sub.current_period_end)).getTime();
        if (Number.isFinite(end) && end <= nowMs) return;
      }
      activeProSet.add(uid);
    });

    const allTrialUids = new Set<string>();
    const activeTrialUids = new Set<string>();
    const convertedTrialUids = new Set<string>();
    const trialUsersMap = new Map<string, any>();

    const profileMap = new Map<string, any>();
    allProfiles.forEach((p: any) => profileMap.set(String(p.id), p));

    const chatCountByUser = new Map<string, number>();
    (chatMessages || []).forEach((m: any) => {
      if (m.role === "user" && m.user_id) {
        const uid = String(m.user_id);
        chatCountByUser.set(uid, (chatCountByUser.get(uid) || 0) + 1);
      }
    });

    trialRows.forEach((row: any) => {
      const uid = String(row.user_id || "");
      if (!uid || adminUserIds.has(uid)) return;
      allTrialUids.add(uid);
      const exp = row.expires_at ? new Date(String(row.expires_at)).getTime() : 0;
      const isConverted = activeProSet.has(uid);
      const isActive = !isConverted && Number.isFinite(exp) && exp > nowMs;
      if (isConverted) {
        convertedTrialUids.add(uid);
      } else if (isActive) {
        activeTrialUids.add(uid);
      }

      trialUsersMap.set(uid, {
        user_id: uid,
        started_at: row.started_at,
        expires_at: row.expires_at,
        status: isConverted ? "converted" : isActive ? "active" : "expired",
        time_left_ms: Math.max(0, exp - nowMs),
      });
    });

    subscriptions.forEach((sub: any) => {
      const uid = String(sub.user_id || "");
      if (!uid || adminUserIds.has(uid)) return;
      if (String(sub.status || "").toLowerCase() === "trialing") {
        allTrialUids.add(uid);
        const end = sub.current_period_end ? new Date(String(sub.current_period_end)).getTime() : 0;
        const isConverted = activeProSet.has(uid);
        const isActive = !isConverted && Number.isFinite(end) && end > nowMs;
        if (isConverted) {
          convertedTrialUids.add(uid);
        } else if (isActive) {
          activeTrialUids.add(uid);
        }

        const existing = trialUsersMap.get(uid);
        const existingExp = existing?.expires_at ? new Date(existing.expires_at).getTime() : 0;
        if (!existing || end > existingExp) {
          trialUsersMap.set(uid, {
            user_id: uid,
            started_at: sub.current_period_start || sub.created_at || existing?.started_at,
            expires_at: sub.current_period_end || existing?.expires_at,
            status: isConverted ? "converted" : isActive ? "active" : "expired",
            time_left_ms: Math.max(0, end - nowMs),
          });
        }
      }
    });

    const trialUsersList = Array.from(trialUsersMap.values()).map((t) => {
      const p = profileMap.get(t.user_id) || {};
      return {
        ...t,
        email: userEmailMap.get(t.user_id) || null,
        display_name: userNameMap.get(t.user_id) || p.display_name || null,
        username: p.username || null,
        telegram_chat_id: p.telegram_chat_id || null,
        whatsapp_number: p.whatsapp_number || null,
        notification_channel: p.notification_channel || null,
        created_at: p.created_at || t.started_at,
        chat_count: chatCountByUser.get(t.user_id) || 0,
      };
    }).sort((a, b) => {
      if (a.status === "active" && b.status !== "active") return -1;
      if (a.status !== "active" && b.status === "active") return 1;
      return new Date(b.started_at || 0).getTime() - new Date(a.started_at || 0).getTime();
    });

    const activeTrialUsers = activeTrialUids.size;
    const totalTrialUsers = allTrialUids.size;
    const convertedTrialUsers = convertedTrialUids.size;
    const expiredTrialUsers = Math.max(0, totalTrialUsers - activeTrialUsers - convertedTrialUsers);

    const nonAdminProfiles = allProfiles.filter((p: any) => !adminUserIds.has(String(p.id)));
    const newUsers30Days = nonAdminProfiles.filter((profile: any) => new Date(profile.created_at).getTime() >= now.getTime() - 30 * 24 * 60 * 60 * 1000).length;
    const newUsers7Days = nonAdminProfiles.filter((profile: any) => new Date(profile.created_at).getTime() >= now.getTime() - 7 * 24 * 60 * 60 * 1000).length;
    const withTelegram = nonAdminProfiles.filter((profile: any) => String(profile.telegram_chat_id || "").trim()).length;
    const langMap: Record<string, number> = {};
    nonAdminProfiles.forEach((profile: any) => {
      const lang = String(profile.language || "en").toLowerCase();
      langMap[lang] = (langMap[lang] || 0) + 1;
    });

    const serviceMap: Record<string, number> = {
      stock_score: 0,
      historical_similarity: 0,
      technical_scanner: 0,
      ai_bot: 0,
    };
    botSubs.forEach((row: any) => {
      if (row.notifications_enabled && row.service_type) serviceMap[row.service_type] = (serviceMap[row.service_type] || 0) + 1;
    });

    let earliestTime = now.getTime();
    nonAdminProfiles.forEach((profile: any) => {
      const time = new Date(profile.created_at).getTime();
      if (Number.isFinite(time) && time < earliestTime) earliestTime = time;
    });
    const daysToLookBack = Math.max(Math.ceil((now.getTime() - earliestTime) / (1000 * 60 * 60 * 24)), 29);
    const signupsByDay: Record<string, number> = {};
    const proSignupsByDay: Record<string, number> = {};
    const toCairoDate = (val: Date | string | number): string => {
      try {
        return new Intl.DateTimeFormat("en-CA", {
          timeZone: "Africa/Cairo",
          year: "numeric",
          month: "2-digit",
          day: "2-digit",
        }).format(new Date(val));
      } catch {
        const d = new Date(val);
        return new Date(d.getTime() + 3 * 60 * 60 * 1000).toISOString().split("T")[0];
      }
    };

    const recsByDay: Record<string, number> = {};
    const localOrdersByDay: Record<string, number> = {};
    const gatewayOrdersByDay: Record<string, number> = {};
    const cashOrdersByDay: Record<string, number> = {};
    for (let i = daysToLookBack; i >= 0; i -= 1) {
      const date = toCairoDate(now.getTime() - i * 24 * 60 * 60 * 1000);
      signupsByDay[date] = 0;
      proSignupsByDay[date] = 0;
      recsByDay[date] = 0;
      localOrdersByDay[date] = 0;
      gatewayOrdersByDay[date] = 0;
      cashOrdersByDay[date] = 0;
    }
    nonAdminProfiles.forEach((profile: any) => {
      const date = toCairoDate(profile.created_at);
      if (date in signupsByDay) signupsByDay[date] += 1;
    });

    // Track Local & Gateway payment orders approved per day (mutually exclusive: gateway vs manual cash)
    let totalGatewayCustomers = 0;
    let totalCashCustomers = 0;
    (paymentOrders || []).forEach((order: any) => {
      if (adminUserIds.has(String(order.user_id))) return;
      const status = String(order.status || "").toLowerCase().trim();
      if (status !== "approved") return;
      const prov = String(order.provider || "").toLowerCase().trim();
      const isGateway = prov === "easykash" || prov === "kashier";
      if (isGateway) totalGatewayCustomers += 1;
      else totalCashCustomers += 1;

      const orderDateStr = order.created_at;
      if (orderDateStr) {
        const date = toCairoDate(orderDateStr);
        if (date in localOrdersByDay) localOrdersByDay[date] += 1;
        if (isGateway && date in gatewayOrdersByDay) gatewayOrdersByDay[date] += 1;
        if (!isGateway && date in cashOrdersByDay) cashOrdersByDay[date] += 1;
      }
    });

    (kashierPayments || []).forEach((kp: any) => {
      if (adminUserIds.has(String(kp.user_id))) return;
      if (String(kp.status || "").toLowerCase().trim() !== "success") return;
      totalGatewayCustomers += 1;
      if (kp.created_at) {
        const date = toCairoDate(kp.created_at);
        if (date in gatewayOrdersByDay) gatewayOrdersByDay[date] += 1;
      }
    });

    // Track Pro subscription starts per day (excluding admin accounts and excluding trial/inactive subscriptions)
    subscriptions.forEach((sub: any) => {
      if (adminUserIds.has(String(sub.user_id))) return;
      const status = String(sub.status || "").toLowerCase().trim();
      // Exclude trial, canceled, or non-active subscriptions from the new Pro timeline
      if (status === "trialing" || status === "canceled" || status === "cancelled") return;
      if (status !== "active") return;

      const subDateStr = sub.current_period_start || sub.created_at;
      if (subDateStr) {
        const date = toCairoDate(subDateStr);
        if (date in proSignupsByDay) proSignupsByDay[date] += 1;
      }
    });

    // Track platform recommendations per day from scan_results
    const scanResults = scanResultsRes?.data || [];
    scanResults.forEach((scan: any) => {
      if (scan.created_at) {
        const date = toCairoDate(scan.created_at);
        if (date in recsByDay) recsByDay[date] += 1;
      }
    });

    // Map daily EGX30 closing index prices
    const egxPrices = egx30Res?.data || [];
    const egxByDay: Record<string, number> = {};
    egxPrices.forEach((row: any) => {
      if (row.date && row.close != null) {
        egxByDay[row.date] = Number(row.close);
      }
    });

    // Seed last known EGX30 closing price before timeline start
    let lastKnownEgx30: number | null = null;
    const sortedTimelineDates = Object.keys(signupsByDay);
    const firstDate = sortedTimelineDates[0];
    const sortedEgxDates = Object.keys(egxByDay).sort();
    for (const d of sortedEgxDates) {
      if (d <= firstDate) {
        lastKnownEgx30 = egxByDay[d];
      } else {
        break;
      }
    }

    // Build timeline with cumulative/daily Pro, recommendations and forward-filled EGX30
    let cumulativePro = 0;
    let cumulativeLocal = 0;
    const growthTimeline = sortedTimelineDates.map((date) => {
      const count = signupsByDay[date] || 0;
      const newPro = proSignupsByDay[date] || 0;
      const newLocal = localOrdersByDay[date] || 0;
      const gatewayPaidCount = gatewayOrdersByDay[date] || 0;
      const cashPaidCount = cashOrdersByDay[date] || 0;
      cumulativePro += newPro;
      cumulativeLocal += newLocal;
      if (egxByDay[date] != null) {
        lastKnownEgx30 = egxByDay[date];
      }
      return {
        date: date.slice(5),
        fullDate: date,
        count, // new daily users
        proCount: newPro, // new daily pro subscribers
        totalPro: cumulativePro, // cumulative active pro subscribers
        localCount: newLocal, // daily local payment customers approved
        totalLocal: cumulativeLocal, // cumulative local payment customers
        gatewayPaidCount, // daily payment gateway (EasyKash / Kashier)
        cashPaidCount, // daily manual cash (Vodafone / InstaPay / Telegram)
        recommendationsCount: recsByDay[date] || 0, // daily recommendations issued
        egx30: egxByDay[date] ?? lastKnownEgx30 ?? null, // EGX30 index closing level
      };
    });

    const GATEWAY_FEE_RATE = 0.04;
    const approvedOrders = [
      ...(paymentOrders || [])
        .filter((p: any) => String(p.status || "").toLowerCase() === "approved" && !adminUserIds.has(String(p.user_id || "")))
        .map((p: any) => {
          const gross = Number(p.amount_egp || 0);
          const net = Math.round(gross * (1 - GATEWAY_FEE_RATE) * 100) / 100;
          return {
            id: String(p.id || ""),
            user_id: String(p.user_id || ""),
            plan_id: String(p.plan_id || "pro"),
            amount_egp: gross,
            net_egp: net,
            provider: String(p.provider || "vodafone_cash"),
            customer_note: p.customer_note || null,
            created_at: p.created_at,
            email: userEmailMap.get(String(p.user_id)) || null,
            display_name: userNameMap.get(String(p.user_id)) || null,
          };
        }),
      ...(kashierPayments || [])
        .filter((p: any) => String(p.status || "").toLowerCase() === "success" && !adminUserIds.has(String(p.user_id || "")))
        .map((p: any) => {
          const gross = Number(p.amount_paid || 0);
          const net = Math.round(gross * (1 - GATEWAY_FEE_RATE) * 100) / 100;
          return {
            id: String(p.order_ref || p.id || ""),
            user_id: String(p.user_id || ""),
            plan_id: "pro",
            amount_egp: gross,
            net_egp: net,
            provider: "kashier",
            customer_note: null,
            created_at: p.created_at,
            email: userEmailMap.get(String(p.user_id)) || null,
            display_name: userNameMap.get(String(p.user_id)) || null,
          };
        }),
    ].sort((a: any, b: any) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());

    const totalLocalCustomers = (paymentOrders || []).filter(
      (p: any) => String(p.status || "").toLowerCase() === "approved" && !adminUserIds.has(String(p.user_id || ""))
    ).length;

    // Build daily & overall User Satisfaction analytics (excluding admin accounts)
    const rawFeedbackRows = chatFeedbackRes && !chatFeedbackRes.error ? (chatFeedbackRes.data || []) : [];
    const satByDay: Record<string, { pos: number; neg: number; npsSum: number; npsCnt: number }> = {};
    for (const date of sortedTimelineDates) {
      satByDay[date] = { pos: 0, neg: 0, npsSum: 0, npsCnt: 0 };
    }
    let satPosTotal = 0;
    let satNegTotal = 0;
    let satNpsSum = 0;
    let satNpsCount = 0;
    let satImplicitCount = 0;
    let satTotalResponses = 0;
    const recentComments: any[] = [];

    for (const fb of rawFeedbackRows) {
      if (fb.user_id && adminUserIds.has(String(fb.user_id))) continue;
      if (fb.telegram_user_id != null && Number(fb.telegram_user_id) === 5149631436) continue;

      const ftype = String(fb.feedback_type || "");
      const rating = fb.rating !== null && fb.rating !== undefined ? Number(fb.rating) : null;
      const dKey = fb.created_at ? toCairoDate(fb.created_at) : "";
      const bucket = dKey && satByDay[dKey] ? satByDay[dKey] : null;
      satTotalResponses += 1;

      if (ftype === "csat") {
        if (rating === 1) {
          satPosTotal += 1;
          if (bucket) bucket.pos += 1;
        } else if (rating === -1) {
          satNegTotal += 1;
          if (bucket) bucket.neg += 1;
        }
      } else if (ftype === "nps" && rating !== null && rating >= 1 && rating <= 5) {
        satNpsSum += rating;
        satNpsCount += 1;
        if (bucket) {
          bucket.npsSum += rating;
          bucket.npsCnt += 1;
        }
        if (rating >= 4) {
          satPosTotal += 1;
          if (bucket) bucket.pos += 1;
        } else {
          satNegTotal += 1;
          if (bucket) bucket.neg += 1;
        }
      } else if (ftype === "implicit_frustration") {
        satImplicitCount += 1;
        satNegTotal += 1;
        if (bucket) bucket.neg += 1;
      }

      if ((fb.comment || fb.reason) && recentComments.length < 8) {
        const uid = fb.user_id ? String(fb.user_id) : "";
        recentComments.push({
          id: fb.id,
          user_label: (uid && (userNameMap.get(uid) || userEmailMap.get(uid))) || (fb.telegram_user_id ? `TG #${fb.telegram_user_id}` : "مستخدم"),
          feedback_type: ftype,
          rating,
          reason: fb.reason || null,
          comment: fb.comment || null,
          channel: fb.channel || null,
          created_at: fb.created_at,
        });
      }
    }

    const dailySatisfaction = sortedTimelineDates.map((date) => {
      const b = satByDay[date] || { pos: 0, neg: 0, npsSum: 0, npsCnt: 0 };
      return {
        date: date.slice(5),
        fullDate: date,
        positiveFeedback: b.pos,
        negativeFeedback: b.neg,
        npsAvg: b.npsCnt > 0 ? Math.round((b.npsSum / b.npsCnt) * 100) / 100 : null,
        totalFeedback: b.pos + b.neg,
      };
    });

    const satDecided = satPosTotal + satNegTotal;
    const satisfactionSummary = {
      satisfactionPct: satDecided > 0 ? Math.round((satPosTotal / satDecided) * 1000) / 10 : null,
      npsAvg: satNpsCount > 0 ? Math.round((satNpsSum / satNpsCount) * 100) / 100 : null,
      npsCount: satNpsCount,
      positiveCount: satPosTotal,
      negativeCount: satNegTotal,
      implicitFrustrationCount: satImplicitCount,
      totalResponses: satTotalResponses,
      recentComments,
    };

    const planMap = analytics.plans;
    return NextResponse.json({
      approvedOrders,
      totalLocalCustomers,
      totalGatewayCustomers,
      totalCashCustomers,
      totalUsers: Math.max(nonAdminProfiles.length, totalProfileCount - adminUserIds.size),
      totalRecommendations: scanResults.length,
      currentEgx30: lastKnownEgx30,
      newUsers30Days,
      newUsers7Days,
      withTelegram,
      telegramRate: nonAdminProfiles.length ? Math.round((withTelegram / nonAdminProfiles.length) * 100) : 0,
      languages: langMap,
      plans: planMap,
      botServices: serviceMap,
      signupGrowth: growthTimeline,
      dailyActiveUsage: analytics.dailyActiveUsage,
      dailyChatUsage: analytics.dailyChatUsage,
      dailySatisfaction,
      satisfactionSummary,
      activeProUsers: analytics.activeProUsers,
      activeTrialUsers,
      totalTrialUsers,
      convertedTrialUsers,
      expiredTrialUsers,
      trialUsers: trialUsersList,
      activeUsers30Days: analytics.activeUsers30Days,
      activeUsers7Days: analytics.activeUsers7Days,
      activeUsers30DaysRate: analytics.activeUsers30DaysRate,
      activeUsers7DaysRate: analytics.activeUsers7DaysRate,
      chatUsers30Days: analytics.chatUsers30Days,
      pageUsers30Days: analytics.pageUsers30Days,
      proActiveUsers30Days: analytics.proActiveUsers30Days,
      proChatUsers: analytics.proChatUsers,
      proPageUsers: analytics.proPageUsers,
      proChatOnlyUsers: analytics.proChatOnlyUsers,
      proPageOnlyUsers: analytics.proPageOnlyUsers,
      proChatRate: analytics.proChatRate,
      proPageRate: analytics.proPageRate,
      paidConversionRate: analytics.paidConversionRate,
      chatMessages: analytics.chatMessages,
      chatSessions: analytics.chatSessions,
      topPages: analytics.topPages,
      proTopPages: analytics.proTopPages,
      activityTelemetryAvailable: !eventsRes.error,
      engagementDataComplete: eventsComplete && chatMessagesComplete,
      chatDataComplete: chatMessagesComplete,
      totalRevenue: analytics.totalRevenue,
      totalPaidOrders: analytics.totalPaidOrders,
      pendingOrders: analytics.pendingOrders,
      rejectedOrders: analytics.rejectedOrders,
      avgOrderValue: analytics.avgOrderValue,
      recentOrders: analytics.recentOrders,
      portfolioUsers: analytics.portfolioUsers,
      totalOpenPositions: analytics.totalOpenPositions,
      topStocks: analytics.topStocks,
      dau: analytics.dau,
      dauRate: analytics.dauRate,
      newUsers14Days: analytics.newUsers14Days,
      retentionRate: analytics.retentionRate,
      emailDomains: analytics.emailDomains,
    }, {
      headers: { 'Cache-Control': 'private, max-age=180, stale-while-revalidate=300' },
    });
  } catch (error) {
    console.error("[admin/users/stats] failed:", error);
    return NextResponse.json({ detail: "Internal error" }, { status: 500 });
  }
}
