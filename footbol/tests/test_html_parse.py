from footbol.html_parse import parse_fixture_result


def test_parse_fixture_result_accepts_a_modern_full_time_score():
    html = '''
    <div class="duelParticipant__home">
      <a href="/team/bournemouth/OtpNdwrc/">Bournemouth</a>
    </div>
    <div class="duelParticipant__score">
      <div class="detailScore__matchInfo">
        <div class="detailScore__wrapper"><span>0</span><span class="detailScore__divider">-</span><span>2</span></div>
        <span class="fixedHeaderDuel__detailStatus">Full-time</span>
      </div>
    </div>
    <div class="duelParticipant__away">
      <a href="/team/hull-city/S66R0t75/">Hull</a>
    </div>
    '''

    result = parse_fixture_result(html)

    assert result is not None
    assert (result.home, result.away, result.score) == ("Bournemouth", "Hull", "0 - 2")


def test_parse_fixture_result_rejects_a_match_that_is_not_finished():
    html = '''
    <div class="duelParticipant__home"><a href="/team/a/one/">A</a></div>
    <div class="duelParticipant__score">
      <div class="detailScore__matchInfo">
        <div class="detailScore__wrapper"><span>1</span><span class="detailScore__divider">-</span><span>0</span></div>
        <span class="fixedHeaderDuel__detailStatus">2nd half</span>
      </div>
    </div>
    <div class="duelParticipant__away"><a href="/team/b/two/">B</a></div>
    '''

    assert parse_fixture_result(html) is None
