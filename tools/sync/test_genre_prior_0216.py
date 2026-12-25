"""Pure genre routing: no renderer, device or file changes."""
import unittest
from pilot_genre import Profile,metadata_priors,legacy_profiles

class GenrePriorTests(unittest.TestCase):
    def test_multilingual_exact_alias_new_metadata_is_optional(self):
        cases={"Hip-Hop/Rap":("хип-хоп",),"Électronique":("электроника",),
               "Электронная музыка":("электроника",),"Рок;Хард-рок;Металл":("рок","хард-рок","метал"),
               "Rock;Hard Rock;Metal":("рок","хард-рок","метал"),
               "Nu/Alternative Metal":("ню-метал","альтернативный метал")}
        for label,want in cases.items():
            with self.subTest(label=label):
                p=Profile("авто",label,{"details":[[50]]*100})
                self.assertEqual(p.name,'авто') # no structural triggers
                self.assertEqual(p.prior_names,want)
                self.assertEqual(p.prior_source,'metadata')
                self.assertEqual(p.timeline,Profile("авто","",{"details":[[50]]*100}).timeline)
    def test_preserve_explicit_artist_and_existing_blend_weights(self):
        p=Profile("пост-рок","sludge metal",{"details":[[50]]*100})
        self.assertEqual(p.name,"пост-рок")
        self.assertEqual(p.prior_names,("пост-рок","сладж-метал"))
        self.assertEqual(p.prior_source,"artist")
        self.assertEqual(Profile("инди-поп","Hip-Hop/Rap",{}).prior_names,("инди-поп",))
        self.assertEqual(Profile("авто","ambient",{}).prior_source,"legacy-tag")
        self.assertEqual(Profile("авто","ambient",{}).name,"эмбиент")
        self.assertEqual(Profile("Hip-Hop/Rap","Metal",{}).prior_source,"artist")
        self.assertEqual(Profile("Hip-Hop/Rap","Metal",{}).prior_name,"хип-хоп")
    def test_unreliable_mixed_or_partial_remains_neutral(self):
        for tag in ("People & Blogs","Music","Comedy","Films/Games","Other","Hip-Hop/Rap;Metal",
                    "rock and unknown genre","no rock","Rock;not-a-genre",""):
            self.assertEqual(metadata_priors(tag),())
        self.assertEqual(Profile("авто","unknown",{}).prior_source,"neutral")
    def test_multiple_prior_not_structural(self):
        p=Profile("авто","Rock & Hard Rock",{"details":[[50]]*100})
        f={"pilot_status":""};p.apply(0,f)
        self.assertEqual(f["genre_profile"],"авто")
        self.assertEqual(f["genre_prior"],"смешанный")
        self.assertEqual(f["genre_prior_names"],("рок","хард-рок"))
        self.assertEqual(f["genre_prior_source"],"metadata")
if __name__=='__main__':unittest.main()
