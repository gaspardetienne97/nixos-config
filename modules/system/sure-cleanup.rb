# Upkeep of Sure's transfers and paycheck/rent categories, run inside the web
# container by sure-upkeep.service (sure.nix, nightly) with `rails runner`.
# First run 2026-12-19 cleaned two years of history; Sure re-matches after a
# rejection, so a run can leave new pending pairs for the next one.
# APPLY=1 changes things; otherwise it only reports what it would do.
#
# Only Sure's own operations are used: Transfer#confirm!, Transfer#reject!,
# Transfer::Matcher#match_with! (both legs already exist, so no transaction is
# created) and Assistant::Function::UpdateTransaction. Nothing is deleted.
#
# A pair is only touched when both legs' names say where the money went
# (vault moves, card payments, the Chase -> SoFi moves) and the amounts are
# exactly opposite. Anything else is listed and left alone.

apply = ENV["APPLY"] == "1"
user = User.where(role: "super_admin").order(:created_at).first or abort("no owner account")
family = user.family
accounts = family.accounts.to_a
named = ->(name) { accounts.select { |a| a.name.casecmp?(name) } }
sofi = named.("SoFi Checking").first or abort("no SoFi Checking account")
chase_checking = named.("TOTAL CHECKING").first
vault_names = [ "Roth IRA", "Emergency Fund", "Car", "Travel", "Taxes" ]
vaults = vault_names.to_h { |n| [ n.downcase, named.(n).find { |a| a.accountable_type == "Depository" } ] }.compact
cards = accounts.select { |a| a.accountable_type == "CreditCard" }
chase_cards = cards.select { |a| a.name == "CREDIT CARD" }
capital_one_cards = cards.select { |a| a.name.casecmp?("VentureOne") }
sofi_savings = named.("SoFi Savings").first
sofi_family = ([ sofi, sofi_savings ] + vaults.values).compact
checking = [ sofi, chase_checking ].compact

# The accounts the other leg may be in, judged from this leg's name and
# account; nil when the name says nothing certain.
expected = lambda do |entry|
  name = entry.name.to_s.upcase
  acct = entry.account
  if sofi_family.include?(acct) && (m = name.match(/\A(?:TO|FROM) (.+?) VAULT\z/)) && (v = vaults[m[1].downcase])
    [ v ]
  elsif sofi_family.include?(acct) && name.match?(/\A(FROM|TO) CHECKING/)
    [ sofi ]
  elsif sofi_family.include?(acct) && name.match?(/\A(FROM|TO) SAVINGS/)
    [ sofi_savings ].compact
  elsif acct == sofi && name.start_with?("ROUNDUP")
    vaults.values # SoFi round-ups go to a vault, never to Savings interest
  elsif vaults.value?(acct) && name.start_with?("ROUNDUP")
    [ sofi ]
  elsif acct == sofi
    if name.include?("CHASE CREDIT CRD")
      chase_cards
    elsif name == "CAPITAL ONE" && capital_one_cards.any?
      capital_one_cards
    elsif name.include?("JPMORGAN CHASE")
      [ chase_checking ].compact
    end
  elsif acct == chase_checking
    [ sofi ] if name.match?(/\ATO CHECKING .*5128/)
  elsif cards.include?(acct)
    checking if name.match?(/AUTOMATIC PAYMENT|AUTOPAY PYMT|PAYMENT THANK|THANK YOU/)
  end
end

agrees = lambda do |a, b|
  ea = expected.(a)
  eb = expected.(b)
  (ea || eb) && (ea.nil? || ea.include?(b.account)) && (eb.nil? || eb.include?(a.account)) &&
    a.amount == -b.amount
end

fmt = ->(e) { "#{e.date} #{e.account.name} | #{e.name} | #{'%.2f' % -e.amount}" }
counts = Hash.new(0)
samples = Hash.new { |h, k| h[k] = [] }
note = lambda do |kind, text|
  counts[kind] += 1
  samples[kind] << text if samples[kind].size < 8
end

family_txn_ids = family.transactions.select(:id)

# 1. Pending auto-matches: confirm the right ones, reject the wrong ones.
Transfer.pending.where(outflow_transaction_id: family_txn_ids).includes(inflow_transaction: { entry: :account }, outflow_transaction: { entry: :account }).find_each do |t|
  out_e = t.outflow_transaction.entry
  in_e = t.inflow_transaction.entry
  known = expected.(out_e) || expected.(in_e)
  if known.nil?
    note.("pending_unknown_left", "#{fmt.(out_e)}  ->  #{fmt.(in_e)}")
  elsif agrees.(out_e, in_e)
    note.("pending_confirmed", "#{fmt.(out_e)}  ->  #{in_e.account.name}")
    t.confirm! if apply
  else
    note.("pending_rejected", "#{fmt.(out_e)}  -x->  #{fmt.(in_e)}")
    t.reject! if apply
  end
rescue => e
  note.("errors", "pending #{t.id}: #{e.class}: #{e.message}")
end

# 2. Legs whose name says where the money went and that are not in a transfer
#    (including those just rejected): pair each with the one exact counterpart.
used = Set.new
family.transactions.includes(entry: :account).find_each do |txn|
  entry = txn.entry
  next if entry.nil? || txn.transfer.present? || used.include?(txn.id)
  next unless (targets = expected.(entry))
  next unless entry.amount.positive? # walk outflows; inflows are their counterparts
  matcher = Transfer::Matcher.new(txn)
  rows = matcher.candidates.reject { |r| used.include?(matcher.counterpart_id(r)) }
  counterparts = Transaction.includes(entry: :account).where(id: rows.map { |r| matcher.counterpart_id(r) }).index_by(&:id)
  fits = rows.filter_map do |r|
    c = counterparts[matcher.counterpart_id(r)]
    next unless c && c.transfer.nil? && targets.include?(c.entry.account) && agrees.(entry, c.entry)
    [ r.date_diff.to_i.abs, c ]
  end.sort_by(&:first)
  if fits.empty?
    note.("unmatched_left", "#{fmt.(entry)} (no exact counterpart in #{targets.map(&:name).uniq.join('/')})")
    next
  end
  c = fits.first.last
  note.("matched", "#{fmt.(entry)}  ->  #{c.entry.account.name} #{c.entry.date}")
  used << txn.id << c.id
  matcher.match_with!(c) if apply
rescue => e
  note.("errors", "match #{txn.id}: #{e.class}: #{e.message}")
end

# 3. Uncategorized transactions whose name and amount always mean the same
#    thing: paychecks, rent cheques, and Venmo/Zelle by size (the owner's
#    choice, 2026-12-19). [pattern, category, direction, amount range]; Sure
#    stores money out as a positive amount. Hermes' weekly categorize skill
#    handles the rest.
cats = family.categories.index_by(&:name)
any = (0..)
rules = [
  [ /CHERRE|REALPAGE/, "Income", :negative?, any ],
  [ /\ACHECK PAID\z/, "Mortgage / Rent", :positive?, any ],
  [ /ZELLE.* FROM /, "Mortgage / Rent", :negative?, 1000.. ],
  [ /ZELLE.* TO /, "Mortgage / Rent", :positive?, 1000.. ],
  [ /ZELLE.* TO /, "Gifts & Donations", :positive?, ...1000 ],
  [ /\AVENMO( PAYMENT| PURCHASE|\z)/, "Food & Drink", :positive?, ...100 ],
  [ /\AVENMO CASHOUT/, "Income", :negative?, any ]
]
updater = Assistant::Function::UpdateTransaction.new(user)
family.transactions.where(category_id: nil).includes(entry: :account).find_each do |txn|
  entry = txn.entry
  next unless entry && txn.transfer.nil?
  rule = rules.find do |re, _, sign, range|
    entry.name.to_s.upcase.match?(re) && entry.amount.public_send(sign) && range.cover?(entry.amount.abs)
  end
  next unless rule && (cat = cats[rule[1]])
  note.("categorized_#{rule[1]}", fmt.(entry))
  updater.call("id" => txn.id, "category_id" => cat.id) if apply
rescue => e
  note.("errors", "category #{txn.id}: #{e.class}: #{e.message}")
end

puts "sure-cleanup #{apply ? 'APPLIED' : 'DRY RUN'}"
counts.sort.each do |kind, n|
  puts "#{kind}: #{n}"
  samples[kind].each { |s| puts "    #{s}" }
end
