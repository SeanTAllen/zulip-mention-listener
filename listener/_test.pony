use "pony_test"
use "json"

actor \nodoc\ Main is TestList
  new create(env: Env) => PonyTest(env, this)

  fun tag tests(test: PonyTest) =>
    test(_ProfileSyntax)
    test(_OriginValidation)
    test(_MentionShapes)
    test(_ResponsePolicy)
    test(_DelayPolicy)
    test(_CodexUpgradeContract)
    test(_CodexFragmentContract)
    test(_CodexRoutingContract)

class \nodoc\ iso _ProfileSyntax is UnitTest
  fun name(): String => "profile/zuliprc"

  fun apply(h: TestHelper) ? =>
    let p =
      _Profiles.parse(
        "[DEFAULT]\nsite: https://realm.example/\nemail=default\n" +
        "[api]\nEMAIL: bot\nKEY: %a=b # literal ; comment\n" +
        "  continued\ncert_bundle = /bundle.pem\n")?
    h.assert_eq[String]("https://realm.example", p.site)
    h.assert_eq[String]("bot", p.email)
    h.assert_eq[String]("%a=b # literal ; comment\ncontinued", p.key)
    h.assert_eq[String]("/bundle.pem", p.ca as String)
    let spaced =
      _Profiles.parse("[api]\nsite=\u00a0https://realm\u3000\n" +
        "email=bot\nkey\u2000=\u00a0value\u00a0\n")?
    h.assert_eq[String]("value", spaced.key)
    let valid = "[api]\nsite=https://realm\nemail=bot\nkey=value\n"
    for invalid in
      [
        valid + "KEY=duplicate"; valid + "[api]\n"
        "[api]\nsite=https://realm\nemail=bot"; valid + "invalid line"
      ].values()
    do
      try _Profiles.parse(invalid)?; h.fail("Accepted invalid profile") end
    end

class \nodoc\ iso _OriginValidation is UnitTest
  fun name(): String => "profile/https-origins"

  fun apply(h: TestHelper) ? =>
    for site in
      [
        "http://localhost"; "https://one@two"; "https://one/route"
        "https://one?q=1"; "https://one#anchor"; "https://one:65536"
        "https://a..b"; "https://-start"; "https://end-"; "https://host:0"
        ("https://" + ("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" +
          "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa") + ".test")
      ].values()
    do
      try _Origin(site)?; h.fail("Accepted invalid HTTPS origin: " + site) end
    end
    h.assert_eq[String](
      "https://realm.example:8765",
      _Origin("https://realm.example:8765/")?)

class \nodoc\ iso _MentionShapes is UnitTest
  fun name(): String => "events/personal-mention"

  fun apply(h: TestHelper) ? =>
    let personal = "<span data-user-id='21' class='user-mention'>@Bot</span>"
    let group =
      "<span class='user-group-mention' data-user-group-id='21'>@Bots</span>"
    for html in
      [
        personal; personal + personal; group + personal
        ("<blockquote>Joe</blockquote>" + personal)
        "<span hidden class='user-mention' data-user-id='21'>x</span>"
        "<span data-user-id='21' hidden class='user-mention'>x</span>"
        "<SPAN data-user-id='2&#49;' CLASS='other user-mention'>text</SPAN>"
      ].values()
    do h.assert_true(_Mention(21)(html)?) end
    for html in
      [
        "<span class data-user-id='21'>x</span>"
        "<span class='user-mention' data-user-id>x</span>"
        group; "<span data-user-id='*' class='user-mention'>@all</span>"
        "<span data-user-id='210' class='user-mention'>x</span>"
        "<span data-user-id='21' class='other-user-mention'>x</span>"
        "<span data-user-id='21' class='silent user-mention'>x</span>"
        ("<blockquote><p>" + personal + "</p></blockquote>")
        ("<pre><code>" + personal + "</code></pre>"); "@Bot"; "&lt;span&gt;"
      ].values()
    do h.assert_false(_Mention(21)(html)?) end
    let input = "{\"type\":\"message\",\"flags\":\"unmentioned\"}"
    let bad = JSONParser.parse(input) as JSONObject
    match _Notice(bad, 21, "https://realm")
    | let f: _Failure =>
      h.assert_eq[String]("Zulip returned invalid message flags.", f.message)
    else h.fail("Expected invalid flags") end

class \nodoc\ iso _ResponsePolicy is UnitTest
  fun name(): String => "transport/http-status-and-transfer-result"

  fun apply(h: TestHelper) ? =>
    for read_400 in [false; true].values() do
      let response = _Response(read_400)
      for (http, keep) in
        [ as (I32, Bool): (0, true); (299, true); (300, false); (399, false)
          (400, read_400); (401, false); (428, false); (429, true)
          (430, false)].values()
      do
        h.assert_eq[Bool](keep, response.wants_body(http))
        h.assert_eq[I32](http, response.finish(0, http) as I32)
        if keep then
          h.assert_true(response.finish(-1, http) is _Interrupted)
        else
          h.assert_eq[I32](http, response.finish(-1, http) as I32)
        end
      end
      for (transfer, diagnostic) in
        [ as (I32, String): (-2, "Zulip TLS certificate verification failed.")
          (-3, "Check the Zulip certificate bundle.")
          (-4, "Cannot initialize the HTTPS client.")].values()
      do
        h.assert_eq[String](
          diagnostic, (response.finish(transfer, 403) as _Failure).message)
      end
    end

class \nodoc\ iso _DelayPolicy is UnitTest
  fun name(): String => "queues/retry-and-expiry"

  fun apply(h: TestHelper) =>
    let policy = _Backoff
    let after = _RetryAfter("{\"retry-after\":41.25}")
    h.assert_eq[F64](41.25, policy.retry(after))
    for expected in [as F64: 2; 4; 8; 16; 30; 30].values() do
      h.assert_eq[F64](expected, policy.retry())
    end
    policy.success()
    h.assert_eq[F64](0, policy.expired())
    h.assert_eq[F64](1, policy.expired())
    h.assert_eq[F64](2, policy.expired())
    policy.success()
    h.assert_eq[F64](0, policy.expired())
    h.assert_eq[F64](1, policy.expired())
