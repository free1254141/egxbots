import { trialJourney } from '../trial-journey';
const now=Date.parse('2026-12-15T10:00:00Z');
describe('trial journey',()=>{
 it.each([[72,'active'],[24,'expiring'],[1,'expiring'],[0,'expired'],[-1,'expired']])('classifies %s hours', (hours,stage)=>{expect(trialJourney({is_trial:true,trial_expires_at:new Date(now+Number(hours)*3600000).toISOString()},now)?.stage).toBe(stage);});
 it('ignores invalid dates',()=>{expect(trialJourney(null,now)).toBeNull();expect(trialJourney({trial_expires_at:'bad'},now)).toBeNull();});
 it.each([{has_paid_subscription:true},{has_paid_before:true},{is_pro:true,is_trial:false}])('excludes paid users %o',flags=>{expect(trialJourney({trial_expires_at:new Date(now+3600000).toISOString(),...flags},now)).toBeNull();});
});
